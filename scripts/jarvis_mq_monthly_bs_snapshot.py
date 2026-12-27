#!/usr/bin/env python3
"""月次BS（法人・個人賃貸・個人AI）の月ごとの保存 — MQ月次更新と同サイクル（既存の jarvis_mq_monthly_refresh に相乗り）

  ~/selenium_env/venv/bin/python scripts/jarvis_mq_monthly_bs_snapshot.py
  ~/selenium_env/venv/bin/python scripts/jarvis_mq_monthly_bs_snapshot.py --dry-run

  # 通常は jarvis_mq_monthly_refresh.py 成功後に自動実行（新しい定時は足さない）
  # 省略したいときだけ: … jarvis_mq_monthly_refresh.py --skip-monthly-bs

保存先の表 kurashift_mq_monthly_bs_snapshots がまだ無い間は、何もせず終わる（月次更新は止めない）。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    env_file = REPO / ".env.jarvis_private"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k = k.strip()
            v = v.strip().strip("'").strip('"')
            if k and k not in os.environ:
                os.environ[k] = v

    env = os.environ.copy()
    env["PATH"] = f"/usr/local/bin:/opt/homebrew/bin:{env.get('PATH', '/usr/bin:/bin')}"
    npx = shutil.which("npx", path=env["PATH"])
    node = shutil.which("node", path=env["PATH"])
    if not npx or not node:
        print("# monthly-bs snapshot failed: npx/node not found", flush=True)
        return 127
    # 事業の口座の一覧（非公開）が読めないまま保存しない
    gen = subprocess.run(
        [node, "scripts/gen-private-data.mjs"],
        cwd=str(REPO / "apps" / "trade-desk"),
        capture_output=True,
        text=True,
        env={**env, "PRIVATE_DATA_REQUIRED": "1"},
    )
    if gen.returncode != 0:
        print(f"# monthly-bs snapshot failed: {(gen.stderr or '')[-300:]}", flush=True)
        return gen.returncode
    cmd = [npx, "--yes", "tsx", "scripts/mqMonthlyBsSnapshot.ts"]
    if args.dry_run:
        cmd.append("--dry-run")
    proc = subprocess.run(
        cmd, cwd=str(REPO / "apps" / "trade-desk"), capture_output=True, text=True, env=env
    )
    raw = (proc.stdout or "").strip()
    if proc.returncode != 0:
        print(f"# monthly-bs snapshot failed: {(proc.stderr or raw)[-500:]}", flush=True)
        return proc.returncode
    try:
        data = json.loads(raw.splitlines()[-1])
    except Exception:
        data = {"ok": True, "raw": raw[-300:]}
    if data.get("skipped"):
        print(f"📎 月次BS保存: スキップ（{data['skipped']}）", flush=True)
    else:
        print(
            f"📎 月次BS保存: ok={data.get('ok')} 入れた版={data.get('inserted')} 変化なし={data.get('unchanged')}",
            flush=True,
        )
    return 0 if data.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
