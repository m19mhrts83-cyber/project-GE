#!/usr/bin/env python3
"""物件進行ゲート — Jarvis／Cursor 上限時の次善（プログラム本線）。

何をする物か:
  Cursor Agent が止まっても、Mac 上の Python だけで次を順に動かす（AI は呼ばない）。
    1. handoff 誤ラベル修復（jarvis_property_gate_114.py --heal-handoff）
    2. 114 振分＋ Slack 投稿（Bカード／Cダイジェスト。jarvis_property_gate_114.py --scan --post）
    3. 保留リマインド（jarvis_property_gate_remind.py）
    4. 本人向け「いまやること」を stdout に出す
  Yes/No は Slack リンク or CLI（511）。

入力:
  引数 --dry-run（投稿・書込なしで振分だけ）／--no-post（Slack 投稿しない）／--skip-heal（1 を飛ばす）。
  子スクリプトが読む秘密（Supabase・Slack など）は呼び出し元の環境変数をそのまま渡す。
  この1本は秘密の値を読まず、出力にも出さない。

出力:
  子スクリプトの出力をそのまま stdout へ流す。終了コードは子が全部 0 なら 0、どれか失敗で 1。
  launchd の runner から来た回だけ、定時の見張り（419）へ 1 行（job=launchd:jarvis.property-gate-114）。

設定（どれも任意。環境変数 → .env.jarvis_private の順。雛形は config/personal.example.env）:
  JARVIS_PROPERTY_GATE_DISABLE=1   何もせず終わる
  JARVIS_PYTHON_MAC                 子スクリプトを動かす Python
                                    （無ければホーム直下 selenium_env/venv/bin/python、それも無ければ起動した Python）
  秘密は .env 二層（.env.jarvis_private）か 1Password の op run で環境変数に入れてから実行する。

画面:
  ブラウザ・Selenium は使わない（selenium_env は Python の置き場の名前だけ）。画面なしで動く。

実行例:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_property_gate_degraded.py
  ~/selenium_env/venv/bin/python scripts/jarvis_property_gate_degraded.py --dry-run

テスト: scripts/tests/test_jarvis_property_gate_degraded.py（子プロセス・ネットワークなし）
正本: docs/AIエージェントチーム/24_Jarvis上限時_物件進行ゲート_次善策_20261012.md
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"


def _setting(key: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む（jarvis_personal_config と同じ読み方）。値は出さない。"""
    try:
        sys.path.insert(0, str(REPO / "scripts"))
        from jarvis_personal_config import personal_value  # noqa: PLC0415

        return (personal_value(key) or "").strip()
    except Exception:  # noqa: BLE001 — 読めない時は環境変数だけ
        return (os.environ.get(key) or "").strip()


def _py() -> str:
    """子スクリプトの Python。設定 JARVIS_PYTHON_MAC → ホーム直下の既定 → 起動した Python の順。"""
    v = _setting("JARVIS_PYTHON_MAC")
    py = Path(v).expanduser() if v else DEFAULT_PY
    return str(py) if py.is_file() else sys.executable


HEARTBEAT_JOB = "launchd:jarvis.property-gate-114"
_RESULT_PREFIX = "KURASHIFT_RESULT:"


def parse_scan_count(blob: str) -> int | None:
    """114 --scan の最後の KURASHIFT_RESULT から、その回で判定した物件の件数を読む。無ければ None。"""
    for line in reversed(blob.splitlines()):
        line = line.strip()
        if line.startswith(_RESULT_PREFIX):
            try:
                n = json.loads(line[len(_RESULT_PREFIX):]).get("count")
                return int(n) if n is not None else None
            except (ValueError, TypeError, AttributeError):
                return None
    return None


def _heartbeat(result: str, seen: int | None, note: str | None = None) -> None:
    """定時の見張り（419）へ1行。launchd の runner から来た回だけ書く。失敗してもゲートは変えない。"""
    try:
        sys.path.insert(0, str(REPO / "scripts"))
        from jarvis_heartbeat import beat_if_scheduled  # noqa: E402

        beat_if_scheduled(HEARTBEAT_JOB, result, seen, note)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ heartbeat: 書けなかった（{type(e).__name__}）", file=sys.stderr)


def _run_tee(cmd: list[str]) -> tuple[int, str]:
    """出力をそのまま流しつつ控える（件数を読むため）。"""
    print("#", " ".join(cmd), flush=True)
    proc = subprocess.Popen(cmd, cwd=str(REPO), env=os.environ.copy(), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    buf: list[str] = []
    assert proc.stdout is not None
    for line in proc.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        buf.append(line)
    return int(proc.wait()), "".join(buf)


def _run(args: list[str], *, dry_run: bool) -> int:
    cmd = [_py(), *args]
    print("#", " ".join(cmd), flush=True)
    if dry_run and "--post" in args:
        # dry-run 時は --post を外して振分だけ
        cmd = [c for c in cmd if c != "--post"]
        cmd.append("--dry-run")
    elif dry_run and "--heal-handoff" not in args:
        if "--dry-run" not in cmd:
            cmd.append("--dry-run")
    r = subprocess.run(cmd, cwd=str(REPO), env=os.environ.copy())
    return int(r.returncode)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-post", action="store_true", help="Slack 投稿しない（振分のみ）")
    ap.add_argument("--skip-heal", action="store_true")
    args = ap.parse_args()

    if (os.environ.get("JARVIS_PROPERTY_GATE_DISABLE") or "").strip() == "1":
        print("JARVIS_PROPERTY_GATE_DISABLE=1 — skip")
        return 0

    # env
    env_path = REPO / ".env.jarvis_private"
    if env_path.is_file() and not os.environ.get("JARVIS_SUPABASE_URL"):
        # 呼び出し元が source していないとき
        print("# hint: source .env.jarvis_private してから実行推奨", file=sys.stderr)

    rc = 0
    if not args.skip_heal:
        rc |= _run(
            [str(REPO / "scripts" / "jarvis_property_gate_114.py"), "--heal-handoff"],
            dry_run=False,
        )

    scan = [str(REPO / "scripts" / "jarvis_property_gate_114.py"), "--scan"]
    if not args.no_post and not args.dry_run:
        scan.append("--post")
    if args.dry_run:
        scan.append("--dry-run")
    scan_rc, scan_out = _run_tee([_py(), *scan])
    rc |= scan_rc
    seen = parse_scan_count(scan_out)
    if scan_rc != 0:
        _heartbeat("error", seen, f"scan exit={scan_rc}")
    else:
        _heartbeat("ok" if seen else "zero", seen)

    # 保留リマインド（未判断Bを1日1回 #consult へ。問合せ済み/重複は自動で外す）
    remind = [str(REPO / "scripts" / "jarvis_property_gate_remind.py")]
    if args.no_post:
        remind.append("--no-post")
    rc |= _run(remind, dry_run=args.dry_run)

    print(
        """
---
📎 次善策（Jarvis 上限時）— 本人がやること
1. Slack #consult の【物件進行ゲート】Bカードを見る
2. Yes / No リンクをタップ（または CLI）:
   ~/selenium_env/venv/bin/python scripts/jarvis_property_gate_511.py --deal-id UUID --yes
   ~/selenium_env/venv/bin/python scripts/jarvis_property_gate_511.py --deal-id UUID --no
3. Mac job worker が動いていれば送信は自動。止まっていれば:
   launchctl kickstart -k gui/$(id -u)/com.matsunoma.jarvis.kurashift-job-worker
4. Cursor / Jarvis は不要（復旧後に会話で振り返るだけでよい）

正本: docs/AIエージェントチーム/24_Jarvis上限時_物件進行ゲート_次善策_20261012.md
---
""",
        flush=True,
    )
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
