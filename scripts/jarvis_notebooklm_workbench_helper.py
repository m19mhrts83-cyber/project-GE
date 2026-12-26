#!/usr/bin/env python3
"""
NotebookLM 作業セット用 localhost ヘルパー（Mac 常駐の小さな HTTP サーバ）。

何をする:
  ダッシュボード /notebooklm から fetch されると、次を行う。
  - GET  <helper_path>（既定 /notebooklm-workbench）
        Finder の作業フォルダ＋NotebookLM を開く（jarvis_notebooklm_workbench_open.open_workbench）。
  - POST /notebooklm-studio  JSON {artifact, prompt_file|prompt_inline, ...}
        scripts/jarvis_notebooklm_studio_run.py を子プロセスで起こす（待たずに 202 を返す）。
        既定は dry_run=true。生成ボタンを押すのは confirm_generate=true を明示した時だけ。
  - GET  /health, /  生存確認。GET /notebooklm-studio  使い方の一言。
  このヘルパー自身は送信・削除をしない。待ち受けは既定で 127.0.0.1 だけ。

必要な設定（値はリポに書かない。見本は config/personal.example.env）:
  config/notebooklm_workbench.yaml  helper_host / helper_port / helper_path（任意で
      helper_default_notebook_key）。作業フォルダ・NotebookLM の URL は open 側が読む。
  NOTEBOOKLM_HELPER_PORT（任意）待ち受けポート。yaml より優先。既定 8766。
  NOTEBOOKLM_STUDIO_PYTHON（任意）Studio runner を動かす Python。無ければ
      $HOME/selenium_env/venv/bin/python（従来どおり）、それも無ければこのヘルパーの Python。
  NOTEBOOKLM_HELPER_NOTEBOOK_KEY（任意）POST で notebook_key が無い時のノート。無ければ yaml の
      helper_default_notebook_key、それも無ければ --notebook-key を渡さず runner の既定に任せる（従来どおり）。
  NOTEBOOKLM_HELPER_LOG（任意）runner の出力の追記先。既定 /tmp/notebooklm_studio_helper.log。
  秘密（ログインの資格情報など）はこのヘルパーでは読まない。launchd の runner
  （launchd/notebooklm_workbench_runner.sh）が <リポ>/.env.jarvis_private を読み込み、
  環境変数のまま子プロセスへ渡る。

画面（ブラウザ）:
  このヘルパーは Selenium もブラウザも使わない。ブラウザを使うのは Studio runner（Playwright）で、
  既定で headless（画面なし）。環境変数 NOTEBOOKLM_BROWSER_DISPLAY（headless|offscreen|headed）
  がそのまま runner に届く。POST の JSON に display を書けば、その1回だけ --display で変えられる。
  Google のログインは runner のプロファイルに残ったものを使う（ログインし直しは
  jarvis_notebooklm_mcp_login.py --headed。画面ロック解除が要るのはその時だけ）。

他の人の環境で変える所:
  上の環境変数（Python の置き場・ポート・ログ）と config/notebooklm_workbench.yaml の
  local_folder（自分の Drive 同期フォルダ）。

起動例:
  python3 scripts/jarvis_notebooklm_workbench_helper.py
  # 既定: http://127.0.0.1:8766/notebooklm-workbench
  python3 scripts/jarvis_notebooklm_workbench_helper.py --dry-run   # 設定だけ表示（待ち受け・起動なし）
  curl -s -X POST http://127.0.0.1:8766/notebooklm-studio \\
    -H 'Content-Type: application/json' -d '{"artifact":"infographic","prompt_inline":"…"}'
  （本番は launchd。登録は launchd/install_notebooklm_workbench_launchd.sh）
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping, Optional
from urllib.parse import urlparse

import yaml

REPO = Path(__file__).resolve().parents[1]
CFG_PATH = REPO / "config" / "notebooklm_workbench.yaml"
STUDIO_SCRIPT = REPO / "scripts" / "jarvis_notebooklm_studio_run.py"
STUDIO_DOCS = "docs/N1_NotebookLM/Jarvis_NotebookLM_Studio自動化.md"

# Studio runner の Python: NOTEBOOKLM_STUDIO_PYTHON → $HOME/selenium_env/venv/bin/python → この Python
STUDIO_PYTHON_ENV = "NOTEBOOKLM_STUDIO_PYTHON"
STUDIO_PYTHON_REL_DEFAULT = Path("selenium_env/venv/bin/python")
NOTEBOOK_KEY_ENV = "NOTEBOOKLM_HELPER_NOTEBOOK_KEY"
LOG_ENV = "NOTEBOOKLM_HELPER_LOG"
LOG_DEFAULT = Path("/tmp/notebooklm_studio_helper.log")
PORT_ENV = "NOTEBOOKLM_HELPER_PORT"
ARTIFACTS = ("infographic", "slide_deck")
DISPLAY_MODES = ("headless", "offscreen", "headed")  # jarvis_notebooklm_studio_lib と同じ


def _cfg() -> dict:
    return yaml.safe_load(CFG_PATH.read_text(encoding="utf-8")) or {}


def _env(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def resolve_studio_python(
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> str:
    """Studio runner 用の Python。指定（または従来の置き場）が在ればそれ、無ければ今の Python。"""
    val = (_env(env).get(STUDIO_PYTHON_ENV) or "").strip()
    cand = Path(val).expanduser() if val else (home or Path.home()) / STUDIO_PYTHON_REL_DEFAULT
    return str(cand if cand.exists() else sys.executable)


def resolve_log_path(env: Optional[Mapping[str, str]] = None) -> Path:
    val = (_env(env).get(LOG_ENV) or "").strip()
    return Path(val).expanduser() if val else LOG_DEFAULT


def resolve_default_notebook_key(
    cfg: Mapping[str, Any], env: Optional[Mapping[str, str]] = None
) -> Optional[str]:
    """POST で notebook_key が無い時のノート。None なら runner の既定に任せる。"""
    val = (_env(env).get(NOTEBOOK_KEY_ENV) or "").strip()
    if val:
        return val
    val = str(cfg.get("helper_default_notebook_key") or "").strip()
    return val or None


def resolve_bind(
    cfg: Mapping[str, Any], env: Optional[Mapping[str, str]] = None
) -> tuple[str, int]:
    host = str(cfg.get("helper_host") or "127.0.0.1")
    port = int(_env(env).get(PORT_ENV) or cfg.get("helper_port") or 8766)
    return host, port


def resolve_helper_path(cfg: Mapping[str, Any]) -> str:
    return str(cfg.get("helper_path") or "/notebooklm-workbench").rstrip("/") or "/"


class BadRequest(ValueError):
    """POST の中身が足りない・おかしい時。"""

    def __init__(self, error: str, **extra: Any) -> None:
        super().__init__(error)
        self.body = {"ok": False, "error": error, **extra}


def build_studio_command(
    payload: Mapping[str, Any],
    *,
    cfg: Optional[Mapping[str, Any]] = None,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> tuple[list[str], dict[str, Any]]:
    """POST の JSON から runner のコマンドを組む（起動はしない）。

    戻り値は (cmd, 応答に載せる要約)。中身が足りなければ BadRequest。
    """
    cfg = {} if cfg is None else cfg
    artifact = str(payload.get("artifact") or "infographic").strip()
    if artifact not in ARTIFACTS:
        raise BadRequest("artifact must be infographic|slide_deck")

    dry_run = bool(payload.get("dry_run", True))
    confirm = bool(payload.get("confirm_generate", False))
    wait_save = bool(payload.get("wait_and_save", False))
    prompt_file = payload.get("prompt_file")
    prompt_inline = payload.get("prompt_inline")
    prompt_section = str(payload.get("prompt_section") or "info")
    notebook_url = payload.get("notebook_url")
    notebook_key = payload.get("notebook_key") or resolve_default_notebook_key(cfg, env)
    display = str(payload.get("display") or "").strip().lower()

    if not prompt_file and not prompt_inline:
        raise BadRequest("prompt_file or prompt_inline required", docs=STUDIO_DOCS)
    if display and display not in DISPLAY_MODES:
        raise BadRequest("display must be headless|offscreen|headed")

    cmd = [
        resolve_studio_python(env, home),
        str(STUDIO_SCRIPT),
        "--artifact",
        artifact,
        f"--prompt-section={prompt_section}",
    ]
    if notebook_key:
        cmd.append(f"--notebook-key={notebook_key}")
    if notebook_url:
        cmd += ["--notebook-url", str(notebook_url)]
    if prompt_file:
        cmd += ["--prompt-file", str(prompt_file)]
    if prompt_inline:
        cmd += ["--prompt-inline", str(prompt_inline)]
    if display:
        cmd += ["--display", display]
    if dry_run:
        cmd.append("--dry-run")
    if confirm:
        cmd.append("--confirm-generate")
    if wait_save:
        cmd.append("--wait-and-save")
    return cmd, {"dry_run": dry_run, "confirm_generate": confirm}


def start_studio(cmd: list[str], log: Path) -> None:
    """runner を非同期に起こす（長時間生成で HTTP をブロックしない）。"""
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(f"\n# start {cmd}\n")
        fh.flush()
        subprocess.Popen(
            cmd,
            cwd=str(REPO),
            stdout=fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def _open_workbench() -> int:
    sys.path.insert(0, str(REPO / "scripts"))
    from jarvis_notebooklm_workbench_open import open_workbench

    return open_workbench(dry_run=False, skip_browser=False)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _cors(self) -> None:
        origin = self.headers.get("Origin") or "*"
        # ローカル／Vercel ダッシュボードからの fetch を許可
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Vary", "Origin")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _json(self, code: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _not_found(self) -> None:
        self.send_response(404)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        cfg = _cfg()
        path = urlparse(self.path).path.rstrip("/") or "/"
        want = resolve_helper_path(cfg)

        if path in ("/health", "/"):
            self._json(200, {"ok": True, "service": "notebooklm-workbench"})
            return

        if path == "/notebooklm-studio":
            self._json(
                200,
                {
                    "ok": True,
                    "hint": "POST with JSON {artifact, prompt_file?, dry_run?} to start Studio runner",
                    "docs": STUDIO_DOCS,
                },
            )
            return

        if path != want:
            self._not_found()
            return

        rc = _open_workbench()
        self._json(200 if rc == 0 else 500, {"ok": rc == 0, "opened": rc == 0})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path != "/notebooklm-studio":
            self._not_found()
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            self._json(400, {"ok": False, "error": "invalid_json"})
            return
        if not isinstance(payload, dict):
            self._json(400, {"ok": False, "error": "invalid_json"})
            return

        try:
            cmd, summary = build_studio_command(payload, cfg=_cfg())
        except BadRequest as e:
            self._json(400, e.body)
            return

        log = resolve_log_path()
        start_studio(cmd, log)
        self._json(202, {"ok": True, "started": True, **summary, "log": str(log), "cmd": cmd})


def describe_config(
    cfg: Mapping[str, Any],
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> list[str]:
    """--dry-run 用。設定の解決結果だけ（秘密は読まない・出さない）。"""
    host, port = resolve_bind(cfg, env)
    key = resolve_default_notebook_key(cfg, env)
    return [
        f"# listen: http://{host}:{port}{resolve_helper_path(cfg)}",
        f"# studio python: {resolve_studio_python(env, home)}",
        f"# studio script: {STUDIO_SCRIPT}",
        f"# default notebook key: {key or '(runner の既定)'}",
        f"# log: {resolve_log_path(env)}",
        f"# browser display: {(_env(env).get('NOTEBOOKLM_BROWSER_DISPLAY') or '(runner の既定 headless)')}",
    ]


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="NotebookLM 作業セット用 localhost ヘルパー")
    ap.add_argument("--dry-run", action="store_true", help="設定だけ表示して終わる（待ち受け・起動なし）")
    args = ap.parse_args(argv)

    cfg = _cfg()
    if args.dry_run:
        for line in describe_config(cfg):
            print(line)
        return 0

    host, port = resolve_bind(cfg)
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"# notebooklm workbench helper http://{host}:{port}{resolve_helper_path(cfg)}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
