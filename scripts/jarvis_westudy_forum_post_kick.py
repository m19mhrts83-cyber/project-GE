#!/usr/bin/env python3
"""WeStudy グルコン投稿 watch を即ドレイン（SIGUSR1）。

何をする物か
------------
常駐の jarvis_westudy_forum_post_watch.py に「今すぐキューを見て」と合図する。
- watch が生きていれば SIGUSR1 を送って終わり（投稿は watch が起動する worker が行う）。
- watch が死んでいれば jarvis_westudy_forum_post_worker.py --i-confirm-post を直接1回実行する。

**どちらの道でも、status=queued の下書きがあればフォーラムへ実際に投稿される。**
様子を見るだけなら --dry-run を付ける（合図も worker の起動もしない）。

使い方
------
  cd <リポ>
  ~/selenium_env/venv/bin/python scripts/jarvis_westudy_forum_post_kick.py --dry-run  # 何をするかだけ表示
  ~/selenium_env/venv/bin/python scripts/jarvis_westudy_forum_post_kick.py            # 実行（投稿されうる）

入力:
- <状態フォルダ>/westudy_forum_post_watch.pid（watch が書く。このスクリプトは読むだけ）
- 引数は --dry-run だけ。知らない引数は実行せずに終了コード 2 で止まる。

出力:
- 標準出力に「# ...」形式のログ。ファイルや DB には書かない（worker は Supabase の状態を更新する）。
- 終了コード: 0=合図した・--dry-run／それ以外=直接実行した worker の終了コード／2=引数の誤り。

設定（省略可。watch と同じ名前・同じ既定。環境変数 → .env.jarvis_private の順に読む。
見本は config/jarvis_westudy_forum_post_watch.example.env）:
- JARVIS_WESTUDY_FORUM_STATE_DIR  pid の置き場（既定: <リポ>/.jarvis_state）。
  watch と食い違うと、動いている watch を見つけられず worker を重ねて起動する。
- JARVIS_WESTUDY_FORUM_PYTHON  worker を動かす Python（既定: JARVIS_PYTHON →
  $HOME/selenium_env/venv/bin/python → それも無ければ今の Python）
- JARVIS_WESTUDY_FORUM_DRAIN_LIMIT（既定 5）  直接実行の時に worker が処理する上限
秘密（Supabase の鍵、WeStudy の ID・パスワード）はここでは読まない。worker が自分で読む。

画面（headless）:
- このスクリプトはブラウザも Selenium も使わない。worker は Playwright で、--show を渡さない限り
  headless。ここからは --show を渡さないので、画面なし・ロック中でも動く。切り替えの設定は要らない。
  画面を見て確かめたい時は worker を直接 --dry-run --show で動かす。

注意:
- pid の番号が生きているかだけを見る。watch が異常終了して pid ファイルが残り、同じ番号を別の
  プロセスが使っていると、そちらへ SIGUSR1 が届く。疑わしい時は --dry-run で番号を見て ps で確かめる。

テスト: python -m unittest scripts/tests/test_jarvis_westudy_forum_post_kick.py
（合図・子プロセス・ネット・ブラウザなし）
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKER = REPO / "scripts" / "jarvis_westudy_forum_post_worker.py"
DEFAULT_LIMIT = 5


def _setting(key: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む。値は表示しない。

    watch は runner が .env.jarvis_private を source した環境で動く。手で叩くこちらは source なしでも
    同じ設定になるよう、ファイルも見る。
    """
    try:
        from jarvis_personal_config import personal_value

        raw = personal_value(key)
    except (ImportError, ValueError):
        print(f"# {key} を設定ファイルから読めないので環境変数だけ見ます", file=sys.stderr)
        raw = os.environ.get(key) or ""
    return os.path.expandvars(raw.strip())


def pid_path() -> Path:
    raw = _setting("JARVIS_WESTUDY_FORUM_STATE_DIR")
    state_dir = REPO / Path(raw).expanduser() if raw else REPO / ".jarvis_state"
    return state_dir / "westudy_forum_post_watch.pid"


def worker_python() -> str:
    raw = _setting("JARVIS_WESTUDY_FORUM_PYTHON") or _setting("JARVIS_PYTHON")
    if raw:
        py = REPO / Path(raw).expanduser()
    else:
        py = Path.home() / "selenium_env" / "venv" / "bin" / "python"
    return str(py if py.exists() else sys.executable)


def drain_limit() -> int:
    raw = _setting("JARVIS_WESTUDY_FORUM_DRAIN_LIMIT")
    if not raw:
        return DEFAULT_LIMIT
    try:
        return int(raw)
    except ValueError:
        print(f"# JARVIS_WESTUDY_FORUM_DRAIN_LIMIT が数字でないので既定 {DEFAULT_LIMIT} を使います")
        return DEFAULT_LIMIT


def read_pid(path: Path) -> int:
    """watch の pid。無い・壊れている・正の数でない時は 0（負の数への合図は他のプロセスに広く届くため）。"""
    if not path.is_file():
        return 0
    try:
        return max(0, int(path.read_text(encoding="utf-8").strip() or "0"))
    except ValueError:
        return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="WeStudy グルコン投稿 watch を即ドレインする（queued があれば実際に投稿される）"
    )
    ap.add_argument(
        "--dry-run", action="store_true", help="何をするかだけ表示する（合図も worker の起動もしない）"
    )
    args = ap.parse_args(argv)

    pid = read_pid(pid_path())
    if pid:
        try:
            os.kill(pid, 0)
            if args.dry_run:
                print(f"# dry-run: watch pid={pid} は生きています → SIGUSR1 を送る所（送っていません）")
                return 0
            os.kill(pid, signal.SIGUSR1)
            print(f"# kicked watch pid={pid} SIGUSR1")
            return 0
        except OSError as e:
            print(f"# watch pid={pid} not alive: {e}")

    cmd = [worker_python(), str(WORKER), "--i-confirm-post", "--limit", str(drain_limit())]
    if args.dry_run:
        print("# dry-run: watch は動いていません → worker --i-confirm-post を起動する所（起動していません）")
        return 0
    print("# watch not running → worker --i-confirm-post", flush=True)
    return subprocess.call(cmd, cwd=str(REPO))


if __name__ == "__main__":
    raise SystemExit(main())
