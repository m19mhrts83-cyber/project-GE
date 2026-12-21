"""selenium の使い方の試験（アイテム570・selenium 4.36.0→4.55.0 の還元）。

1. リポの Python で selenium を読み込む所に、4.x で消えた・挙動が変わった書き方が無い。
   - find_element(s)_by_*（4.3 で削除）
   - webdriver.Chrome 等への executable_path / chrome_options / desired_capabilities など（4.10 で削除）
   - Options の .headless への代入（4.13 で削除。今は --headless=new を渡す）
   - By.CLASS_NAME に空白入りの名前（4.37 から InvalidSelectorException）
   - FirefoxBinary（4.40 で削除）・FTP プロキシ（4.40 で削除）・Firefox profile の拡張/証明書（4.50 で削除）
   - driver.webextension（4.53 で非推奨）
2. Chrome がある環境では、リポの create_driver（westudy_lesson_pages・westudy_forum_all）で画面なしの
   Chrome を起動し、127.0.0.1 の静的ページだけで、リポが使う書き方（ID/NAME/CSS/XPATH/TAG・iframe・
   execute_script・cookie・CDP・browser ログ）を通す。実サイトには行かない・ログインしない。

CI は 3.9 では 4.36.0、3.14 では 4.55.x が入るので、両方の版で同じ試験が通ることを見る。
"""
from __future__ import annotations

import ast
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ALFRED = REPO / "ProgramCode" / "alfred_python"

try:
    import selenium  # noqa: F401

    HAVE_SELENIUM = True
except ImportError:
    HAVE_SELENIUM = False

REMOVED_DRIVER_KWARGS = {
    "executable_path",
    "chrome_options",
    "firefox_options",
    "desired_capabilities",
    "service_log_path",
    "service_args",
    "port",
    "log_path",
}
DRIVER_CLASSES = {"Chrome", "Firefox", "Edge", "Safari", "ChromiumEdge", "Ie", "Remote"}
REMOVED_NAMES = {"FirefoxBinary"}
REMOVED_ATTRS = {
    "webextension": "driver.webextension（4.53 で非推奨）",
    "add_extension": "Firefox profile の拡張（4.50 で削除）",
    "set_preference_cert": "Firefox profile の証明書（4.50 で削除）",
    "ftpProxy": "FTP プロキシ（4.40 で削除）",
    "ftp_proxy": "FTP プロキシ（4.40 で削除）",
}


def _tracked_py_files() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", "*.py"], cwd=REPO, capture_output=True, check=True, timeout=30
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [REPO / p for p in out.decode("utf-8").split("\0") if p]


def _uses_selenium(src: str) -> bool:
    return "from selenium" in src or "import selenium" in src


def _problems(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return []
    rel = path.relative_to(REPO)
    bad: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if node.attr.startswith(("find_element_by_", "find_elements_by_")):
                bad.append(f"{rel}:{node.lineno} {node.attr}（4.3 で削除）")
            elif node.attr in REMOVED_ATTRS:
                bad.append(f"{rel}:{node.lineno} {REMOVED_ATTRS[node.attr]}")
        elif isinstance(node, ast.Name) and node.id in REMOVED_NAMES:
            bad.append(f"{rel}:{node.lineno} {node.id}（4.40 で削除）")
        elif isinstance(node, ast.alias) and node.name.split(".")[-1] in REMOVED_NAMES:
            bad.append(f"{rel} import {node.name}（4.40 で削除）")
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Attribute) and t.attr == "headless":
                    bad.append(f"{rel}:{node.lineno} .headless への代入（4.13 で削除）")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            f = node.func
            if f.attr in DRIVER_CLASSES and "webdriver" in ast.unparse(f.value):
                for k in node.keywords:
                    if k.arg in REMOVED_DRIVER_KWARGS:
                        bad.append(f"{rel}:{node.lineno} webdriver.{f.attr}({k.arg}=)（4.10 で削除）")
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    bad.append(f"{rel}:{node.lineno} webdriver.{f.attr}('パス')（4.10 で削除）")
            # By.CLASS_NAME, "a b" → 4.37 から InvalidSelectorException
            if f.attr in {"find_element", "find_elements"} and len(node.args) >= 2:
                by, val = node.args[0], node.args[1]
                if (
                    isinstance(by, ast.Attribute)
                    and by.attr == "CLASS_NAME"
                    and isinstance(val, ast.Constant)
                    and isinstance(val.value, str)
                    and " " in val.value.strip()
                ):
                    bad.append(f"{rel}:{node.lineno} By.CLASS_NAME に空白入り（4.37 から例外）")
    return bad


class RepoUsageTest(unittest.TestCase):
    def setUp(self) -> None:
        files = _tracked_py_files()
        if not files:
            self.skipTest("git ls-files が使えない")
        self.files = [
            f
            for f in files
            if "tests" not in f.relative_to(REPO).parts
            and f.exists()
            and _uses_selenium(f.read_text(encoding="utf-8", errors="replace"))
        ]

    def test_found_some_users(self) -> None:
        self.assertGreaterEqual(len(self.files), 10)

    def test_no_removed_api(self) -> None:
        bad = [b for f in self.files for b in _problems(f)]
        self.assertEqual(bad, [], "selenium 4 で消えた・変わった書き方")

    def test_detector_catches_old_style(self) -> None:
        with tempfile.TemporaryDirectory(dir=REPO) as d:
            p = Path(d) / "old_style.py"
            p.write_text(
                "from selenium import webdriver\n"
                "from selenium.webdriver.common.by import By\n"
                "from selenium.webdriver.firefox.firefox_binary import FirefoxBinary\n"
                "d = webdriver.Chrome(executable_path='/x', chrome_options=None)\n"
                "o = webdriver.ChromeOptions(); o.headless = True\n"
                "d.find_element_by_id('x')\n"
                "d.find_elements(By.CLASS_NAME, 'a b')\n"
                "d.webextension.install('x')\n",
                encoding="utf-8",
            )
            got = "\n".join(_problems(p))
        for needle in ("FirefoxBinary", "executable_path", "chrome_options", ".headless",
                       "find_element_by_id", "CLASS_NAME", "webextension"):
            self.assertIn(needle, got)


def _chrome_binary() -> str | None:
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        p = shutil.which(name)
        if p:
            return p
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    return mac if os.path.exists(mac) else None


def _smoke() -> dict:
    """子プロセスで動かす（他の試験が sys.modules に入れた偽の selenium と混ざらないように）。"""
    sys.path.insert(0, str(ALFRED))
    root = Path(tempfile.mkdtemp())
    (root / "index.html").write_text(
        '<!doctype html><html><head><meta charset="utf-8"><title>t</title></head><body>'
        '<form><input id="user_login" name="log"><input name="pwd" type="password"></form>'
        '<div class="post"><a href="#">one</a></div><div class="post"><a href="#">two</a></div>'
        '<iframe src="/frame.html"></iframe>'
        '<script>document.cookie="k=v; path=/"; console.log("hello-log");</script></body></html>',
        encoding="utf-8",
    )
    (root / "frame.html").write_text(
        '<!doctype html><html><body><video><track kind="subtitles" src="/a.vtt" srclang="ja"></video></body></html>',
        encoding="utf-8",
    )

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(root), **k)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    import selenium as se
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    import westudy_lesson_pages as wlp

    wlp.log = lambda *a, **k: None
    out: dict = {"selenium": se.__version__}
    t0 = time.perf_counter()
    d = wlp.create_driver(headless=True)
    out["launch_sec"] = round(time.perf_counter() - t0, 2)
    try:
        d.get(base + "/index.html")
        WebDriverWait(d, 15).until(EC.presence_of_element_located((By.ID, "user_login")))
        out["by_id"] = d.find_element(By.ID, "user_login").get_attribute("name")
        out["by_name"] = d.find_element(By.NAME, "pwd").get_attribute("type")
        out["by_css"] = len(d.find_elements(By.CSS_SELECTOR, "div.post a"))
        out["by_xpath"] = d.find_element(By.XPATH, "//div[@class='post'][2]/a").text
        out["js"] = d.execute_script("return !!document.querySelector(arguments[0]);", "#user_login")
        out["cookies"] = sorted(c["name"] for c in d.get_cookies())
        out["cdp"] = d.execute_cdp_cmd("Runtime.evaluate", {"expression": "1+1"})["result"]["value"]
        d.switch_to.frame(d.find_elements(By.TAG_NAME, "iframe")[0])
        out["frame_track"] = d.execute_script("return document.querySelectorAll('track').length")
        d.switch_to.default_content()
        out["back_default"] = len(d.find_elements(By.TAG_NAME, "iframe"))
    finally:
        d.quit()

    import westudy_forum_all as wfa

    wfa.log = lambda *a, **k: None
    d2 = wfa.create_driver()
    try:
        d2.get(base + "/index.html")
        deadline = time.time() + 5
        seen = False
        while time.time() < deadline and not seen:
            seen = any("hello-log" in (e.get("message") or "") for e in d2.get_log("browser"))
            time.sleep(0.2)
        out["forum_browser_log"] = seen
        out["forum_webdriver_flag"] = d2.execute_script("return navigator.webdriver")
    finally:
        d2.quit()
    srv.shutdown()
    srv.server_close()
    shutil.rmtree(root, ignore_errors=True)
    return out


@unittest.skipUnless(HAVE_SELENIUM, "selenium が無い")
@unittest.skipUnless(_chrome_binary(), "Chrome が無い")
class HeadlessSmokeTest(unittest.TestCase):
    def test_repo_create_driver_on_local_page(self) -> None:
        env = dict(os.environ)
        env.pop("WESTUDY_CHROME_BINARY", None)
        env.pop("WESTUDY_CHROMEDRIVER", None)
        # CI の Ubuntu は chromedriver を置いている。有れば使い、無ければ Selenium Manager に任せる
        drv = os.environ.get("CHROMEWEBDRIVER")
        if drv and os.path.exists(os.path.join(drv, "chromedriver")):
            env["WESTUDY_CHROMEDRIVER"] = os.path.join(drv, "chromedriver")
        r = subprocess.run(
            [sys.executable, __file__, "--smoke"], capture_output=True, text=True, timeout=180, env=env, cwd=REPO
        )
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        got = json.loads(r.stdout.strip().splitlines()[-1])
        expect = {
            "by_id": "log",
            "by_name": "password",
            "by_css": 2,
            "by_xpath": "two",
            "js": True,
            "cookies": ["k"],
            "cdp": 2,
            "frame_track": 1,
            "back_default": 1,
            "forum_browser_log": True,
        }
        self.assertEqual({k: got.get(k) for k in expect}, expect, got)
        # excludeSwitches・CDP 注入で navigator.webdriver を隠す仕掛けが効いている
        self.assertFalse(got.get("forum_webdriver_flag"), got)


if __name__ == "__main__":
    if "--smoke" in sys.argv:
        print(json.dumps(_smoke(), ensure_ascii=False))
    else:
        unittest.main()
