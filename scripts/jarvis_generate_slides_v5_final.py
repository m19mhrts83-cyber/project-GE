#!/usr/bin/env python3
"""NotebookLM Studio でスライド資料を1本作り、PDF と PNG で保存する（v5 Final）。

何をするか
  1. ログイン済みの専用 Chrome プロファイルでノートを開く（画面なし）
  2. Studio の「スライド資料」に設定ファイルの指示文（prompt）を入れて「生成」を押す
  3. 生成が終わるのを待ち（既定で最大7分）、いちばん新しい資料の PDF を保存する
  4. PDF を1ページずつ PNG（150dpi）にする
  実行するたびにノートへ資料が1本増え、同じ名前の PDF・PNG は上書きする。
  汎用の入口は scripts/jarvis_notebooklm_studio_run.py。こちらは決まった1案件を同じ手順で作り直す時に使う。

入力
  - 設定ファイル（YAML）。書き方の見本は config/generate_slides_v5.example.yaml
    本物は config/generate_slides_v5.private.yaml（家族の名前・学校・ノートの URL を含むので公開リポに入れない。
    正本は非公開リポ project-GE-private の同じ場所）
  - NotebookLM のノート。指示文が名前を挙げるソースは、先にノートへ入れておく
出力
  - <output_dir>/<pdf_name>
  - <output_dir>/<png_dir_name>/slide_1.png, slide_2.png, …
終了コード
  0=完了 / 1=ダウンロード URL か PDF を取れなかった / 2=設定が無い・誤っている、部品が無い（ブラウザは開かない）

設定ファイルの探し方（上が優先）
  1. --config <パス>
  2. 環境変数か .env.jarvis_private の JARVIS_SLIDES_V5_CONFIG
  3. この checkout の config/generate_slides_v5.private.yaml → 非公開リポの clone の同じ場所
専用プロファイルの場所は NOTEBOOKLM_STUDIO_PROFILE → 設定の profile_dir → 既定の場所。
プロファイルはログイン済みの鍵と同じ扱い。リポにも共有フォルダにも置かない。

必要なもの
  Google Chrome と、playwright・pymupdf・pyyaml の入った Python（--check-config は pyyaml だけでよい）。
  ログインが切れた時: scripts/jarvis_notebooklm_mcp_login.py --profile studio --headed

実行例
  ~/selenium_env/venv/bin/python scripts/jarvis_generate_slides_v5_final.py --check-config   # 設定だけ見る
  ~/selenium_env/venv/bin/python scripts/jarvis_generate_slides_v5_final.py                  # 生成して保存
"""
from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402
from jarvis_private_config import PrivateConfigError, resolve  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
CONFIG_REL = "config/generate_slides_v5.private.yaml"
CONFIG_ENV = "JARVIS_SLIDES_V5_CONFIG"
PROFILE_ENV = "NOTEBOOKLM_STUDIO_PROFILE"
DEFAULT_PROFILE = "~/Library/Application Support/notebooklm-studio/chrome_profile"
DEFAULT_PNG_DIR_NAME = "slides_png_v5"
DEFAULT_TIMEOUT_SEC = 420  # 最大7分
EXIT_CONFIG = 2


class ConfigError(RuntimeError):
    """設定が無い・誤っている。文面には設定の中身（名前・URL）を入れない。"""


@dataclass(frozen=True)
class Config:
    notebook_url: str
    output_dir: Path
    pdf_name: str
    png_dir_name: str
    profile_dir: Path
    timeout_sec: int
    prompt: str

    @property
    def pdf_path(self) -> Path:
        return self.output_dir / self.pdf_name

    @property
    def png_dir(self) -> Path:
        return self.output_dir / self.png_dir_name


def _path(raw: str) -> Path:
    """~ を開く。相対パスはリポの直下から数える（起動した場所に左右されない）。"""
    path = Path(raw).expanduser()
    return path if path.is_absolute() else REPO / path


def find_config(override: str | None = None) -> Path:
    raw = (override or "").strip() or personal_value(CONFIG_ENV)
    if not raw:
        try:
            return resolve(CONFIG_REL, REPO)
        except PrivateConfigError as e:
            raise ConfigError(f"{e}（書き方の見本: config/generate_slides_v5.example.yaml）") from e
    path = _path(raw)
    if not path.is_file():
        raise ConfigError(f"--config か {CONFIG_ENV} で指定した設定ファイルがありません")
    return path


def load_config(path: Path) -> Config:
    try:
        import yaml
    except ImportError as e:
        raise ConfigError("PyYAML が必要です") from e
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        # 例外の本文には中身の行が入るので、つなげて出さない
        raise ConfigError("設定ファイルを YAML として読めません") from None
    if not isinstance(data, dict):
        raise ConfigError("設定ファイルの中身が「項目: 値」の形ではありません")

    def text(key: str, default: str = "") -> str:
        value = data.get(key)
        if value is None:
            value = default
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"設定の {key} が空か、文字ではありません")
        return value

    def name(key: str, default: str = "") -> str:
        value = text(key, default)
        if Path(value).name != value or value == "..":
            raise ConfigError(f"設定の {key} は名前だけにしてください（フォルダは output_dir に書く）")
        return value

    url = text("notebook_url")
    if not url.startswith("https://"):
        raise ConfigError("設定の notebook_url は https:// で始めてください")
    timeout = data.get("timeout_sec", DEFAULT_TIMEOUT_SEC)
    if type(timeout) is not int or timeout <= 0:
        raise ConfigError("設定の timeout_sec は1以上の整数にしてください")
    return Config(
        notebook_url=url,
        output_dir=_path(text("output_dir")),
        pdf_name=name("pdf_name"),
        png_dir_name=name("png_dir_name", DEFAULT_PNG_DIR_NAME),
        profile_dir=_path(personal_value(PROFILE_ENV) or text("profile_dir", DEFAULT_PROFILE)),
        timeout_sec=timeout,
        prompt=text("prompt"),
    )


def check_config(cfg: Config) -> int:
    """ブラウザもネットも使わず、設定が読めたかだけを出す（名前・URL・指示文の中身は出さない）。"""
    print("設定: OK")
    print(f"指示文: {len(cfg.prompt)}文字")
    print(f"出力先フォルダ: {'あり' if cfg.output_dir.is_dir() else 'なし（実行時に作る）'}")
    print(f"専用プロファイル: {'あり' if cfg.profile_dir.is_dir() else 'なし（先にログインが必要）'}")
    print(f"生成待ちの上限: {cfg.timeout_sec}秒")
    return 0


def _start_playwright():
    """playwright は使う時だけ読む（--check-config と単体テストは無しで動く）。"""
    from playwright.sync_api import sync_playwright

    return sync_playwright().start()


def run_generation(cfg: Config):
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    cfg.png_dir.mkdir(parents=True, exist_ok=True)

    pw = _start_playwright()
    browser = pw.chromium.launch_persistent_context(
        user_data_dir=str(cfg.profile_dir),
        headless=True,
        channel="chrome",
        args=["--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"],
        accept_downloads=True,
    )
    page = browser.pages[0] if browser.pages else browser.new_page()
    page.goto(cfg.notebook_url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(3000)

    # 1. 「スライド資料」タイルをクリック
    print("Step 1: Clicking 'スライド資料' tile...")
    ok = page.evaluate("""() => {
        const panel = document.querySelector('section.studio-panel');
        if (!panel) return false;
        const el = [...panel.querySelectorAll('*')].find(
            e => (e.innerText || '').trim() === 'スライド資料'
        );
        if (!el) return false;
        (el.closest('button') || el.closest('[role=button]') || el).click();
        return true;
    }""")
    if not ok:
        page.locator("section.studio-panel").get_by_text("スライド資料", exact=True).first.click(force=True)
    page.wait_for_timeout(2500)

    # 2. プロンプト入力
    print("Step 2: Filling prompt...")
    ta = page.locator('textarea[aria-label="指示"]')
    if ta.count() == 0:
        ta = page.locator("textarea")
    ta.first.fill(cfg.prompt)
    page.wait_for_timeout(1000)

    # 3. 「生成」ボタンクリック
    print("Step 3: Clicking '生成' button...")
    gen_btn = page.locator('button:has-text("生成")').first
    gen_btn.click(force=True)
    print("Generation triggered successfully!")
    page.wait_for_timeout(3000)

    # 4. 生成完了ポーリング
    print("Step 4: Polling for generation to finish...")
    start_time = time.time()
    saw_generating = False
    while time.time() - start_time < cfg.timeout_sec:
        page.wait_for_timeout(10000)
        t = page.locator("section.studio-panel").inner_text()
        elapsed = int(time.time() - start_time)
        if "スライド資料を生成しています" in t or "生成しています" in t:
            saw_generating = True
            print(f"[{elapsed}s] Generating in progress...")
        else:
            if saw_generating:
                print(f"[{elapsed}s] Generation finished! Waiting 5s...")
                page.wait_for_timeout(5000)
                break
            else:
                print(f"[{elapsed}s] Waiting for indicator...")

    page.wait_for_timeout(3000)

    # 5. ダウンロードURLのキャプチャ
    print("Step 5: Capturing download URL...")
    panel = page.locator("section.studio-panel")
    container = panel.locator(".artifact-library-container")
    first_item = container.locator("> *").first
    print("Newest artifact item:", repr(first_item.inner_text()[:60]))

    more_btn = first_item.locator('button:has-text("more_vert")').first
    if not more_btn.is_visible():
        more_btn = panel.locator('button:has-text("more_vert")').first

    more_btn.click(force=True)
    page.wait_for_timeout(1500)

    pdf_item = page.locator('[role="menuitem"]:has-text("PDF")').first
    print("PDF menu item visible:", pdf_item.is_visible())

    dl_url = None
    try:
        with browser.expect_page(timeout=8000) as p_info:
            pdf_item.click(force=True)
        popup = p_info.value
        try:
            with popup.expect_download(timeout=10000) as dl_info:
                dl = dl_info.value
                dl_url = dl.url
                print("Captured download URL:", dl_url)
        except Exception as e:
            print("Download listener note:", e)
    except Exception as e:
        print("Popup listener note:", e)

    browser.close()
    pw.stop()
    return dl_url


def fetch_pdf(cfg: Config, dl_url: str):
    print(f"\nStep 6: Fetching PDF binary from URL: {dl_url[:80]}...")
    pw = _start_playwright()
    browser = pw.chromium.launch_persistent_context(
        user_data_dir=str(cfg.profile_dir),
        headless=True,
        channel="chrome",
        args=["--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"],
    )
    page = browser.pages[0] if browser.pages else browser.new_page()
    page.goto(cfg.notebook_url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(2000)

    res = page.request.get(dl_url)
    print("Fetch response status:", res.status)
    if res.ok:
        cfg.pdf_path.write_bytes(res.body())
        print(f"SUCCESS! Wrote {len(res.body())} bytes to {cfg.pdf_path}")
    else:
        print("ERROR: Fetch failed with status", res.status)
        browser.close()
        pw.stop()
        return False

    browser.close()
    pw.stop()
    return True


def render_png(cfg: Config):
    import fitz

    print("\nStep 7: Rendering PDF pages to PNG...")
    doc = fitz.open(str(cfg.pdf_path))
    print(f"Total pages: {len(doc)}")
    for i, p in enumerate(doc):
        pix = p.get_pixmap(dpi=150)
        img_file = cfg.png_dir / f"slide_{i+1}.png"
        pix.save(str(img_file))
        print(f"Rendered: {img_file} ({pix.width}x{pix.height})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NotebookLM Studio でスライド資料を作り、PDF と PNG で保存する")
    parser.add_argument("--config", help=f"設定ファイル（既定: {CONFIG_ENV} → {CONFIG_REL}）")
    parser.add_argument("--check-config", action="store_true", help="ブラウザを開かず設定だけ確かめる")
    args = parser.parse_args(argv)
    try:
        cfg = load_config(find_config(args.config))
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CONFIG
    if args.check_config:
        return check_config(cfg)

    try:  # 生成してノートに資料を増やした後で「部品が無い」と止まらないよう、先に確かめる
        import fitz  # noqa: F401
        import playwright.sync_api  # noqa: F401
    except ImportError as e:
        print(f"ERROR: 必要な部品がありません: {e.name}（playwright と pymupdf の入った Python で動かす）", file=sys.stderr)
        return EXIT_CONFIG

    dl_url = run_generation(cfg)
    if not dl_url:
        print("ERROR: Could not capture download URL!")
        return 1
    if not fetch_pdf(cfg, dl_url):
        return 1
    render_png(cfg)
    print("\nALL TASKS COMPLETED SUCCESSFULLY!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
