#!/usr/bin/env python3
"""KPI ボードの「担当に渡す」を拾って、大佐へ1通出す（アイテム592・2026-12-23 大佐了承）。

流れ（docs/AIエージェントチーム/79_KPIボード_20261223.md の 6〜7）:
  6. Supabase kpi_board_actions の action=handoff・handoff_state=pending の行を読む
  7. 1行ごとに `orca orchestration send --to bot:★000特命_シャア大佐 --type handoff` で1通出す
     - 送れたら handoff_state=sent・handoff_at を書く
     - 送れなかったら handoff_tries を1つ増やす。3回続けて失敗したら handoff_state=failed（画面の札が赤になる）

本文に入れるのは 行の題・値・開く先・押した時刻だけ（取引先名・金額は入れない）。
AI は呼ばない。外への送信・削除はしない（Orca の中の連絡だけ）。

使い方:
  python3 scripts/jarvis_kpi_board_handoff.py            # 何を出すかを見るだけ（書かない・送らない）
  python3 scripts/jarvis_kpi_board_handoff.py --apply    # 実際に出して、行に結果を書く
定時にするなら launchd で5分おき（登録は PR の点検の後に大佐が行う）。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

JST = timezone(timedelta(hours=9))
BOT = "bot:★000特命_シャア大佐"
BASE_URL = "https://jarvis-dashboard-amber.vercel.app"
MAX_TRIES = 3
SEND_TIMEOUT = 60
TABLE = "kpi_board_actions"

Sender = Callable[[str, str], None]


def _hm(iso: str | None) -> str:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(JST)
    except (TypeError, ValueError):
        return "不明"
    return f"{d.month}/{d.day} {d.hour:02d}:{d.minute:02d}"


def safe_href(href: Any) -> str:
    """開く先はアプリの中の道だけ。それ以外はボードへ。"""
    h = str(href or "").strip()
    return h if h.startswith("/") and not h.startswith("//") else "/kpi/boards"


def message(row: dict[str, Any], base_url: str = BASE_URL) -> tuple[str, str]:
    """1通の題と本文（apps/jarvis-dashboard/lib/kpiBoardActions.ts の handoffText と同じ形）。"""
    title = (str(row.get("title") or "").strip() or "（題なし）")[:200]
    value = (str(row.get("value") or "").strip())[:60]
    head = f"【KPI ボードから担当に渡す】{title}" + (f"（{value}）" if value else "")
    body = "\n".join([
        head,
        f"押した時刻: {_hm(row.get('created_at'))}",
        "開く先:",
        base_url.rstrip("/") + safe_href(row.get("href")),
        "アイテムにして担当へ振ってください。",
    ])
    return f"KPI ボードから: {title}"[:120], body


def find_orca() -> str | None:
    w = shutil.which("orca")
    if w:
        return w
    for p in (Path.home() / ".local/bin/orca", Path("/usr/local/bin/orca"), Path("/opt/homebrew/bin/orca")):
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


def orca_sender(orca: str) -> Sender:
    def send(subject: str, body: str) -> None:
        fd, bp = tempfile.mkstemp(prefix="kpi_board_handoff_", suffix=".txt")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(body)
            os.chmod(bp, 0o600)
            r = subprocess.run([orca, "orchestration", "send", "--to", BOT, "--type", "handoff",
                                "--subject", subject, "--body-file", bp],
                               capture_output=True, text=True, timeout=SEND_TIMEOUT)
            if r.returncode != 0:
                raise RuntimeError(f"send 失敗 (exit {r.returncode})")
        finally:
            try:
                os.unlink(bp)
            except OSError:
                pass
    return send


def plan_update(row: dict[str, Any], error: str | None, now: datetime) -> dict[str, Any]:
    """送った結果から、行に書く値を決める。失敗は MAX_TRIES 回目で failed。"""
    if error is None:
        return {"handoff_state": "sent", "handoff_at": now.astimezone(timezone.utc).isoformat(timespec="seconds"), "handoff_error": None}
    tries = int(row.get("handoff_tries") or 0) + 1
    return {"handoff_state": "failed" if tries >= MAX_TRIES else "pending", "handoff_tries": tries, "handoff_error": error[:300]}


def run(rows: list[dict[str, Any]], send: Sender, write: Callable[[Any, dict[str, Any]], None], *, apply: bool,
        now: datetime | None = None, base_url: str = BASE_URL, out: Callable[[str], None] = print) -> dict[str, int]:
    """pending の行を1通ずつ出す。apply でなければ何も送らず・書かない。"""
    now = now or datetime.now(JST)
    n = {"seen": len(rows), "sent": 0, "retry": 0, "failed": 0}
    for row in rows:
        subject, body = message(row, base_url)
        if not apply:
            out(f"[見るだけ] id={row.get('id')} {subject}")
            continue
        err: str | None = None
        try:
            send(subject, body)
        except Exception as e:  # noqa: BLE001 — 1行の失敗で残りを止めない
            err = f"{type(e).__name__}: {e}"
        upd = plan_update(row, err, now)
        write(row.get("id"), upd)
        key = "sent" if err is None else ("failed" if upd["handoff_state"] == "failed" else "retry")
        n[key] += 1
        out(f"id={row.get('id')} → {upd['handoff_state']}" + (f"（{upd.get('handoff_tries')}回目の失敗）" if err else ""))
    return n


def _load_env_file() -> None:
    """~/git-repos/.env.jarvis_private を読む（値は出さない・既にある env は上書きしない）。"""
    for f in (Path.home() / "git-repos/.env.jarvis_private", Path(__file__).resolve().parents[1] / ".env.jarvis_private"):
        if not f.is_file():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.replace("export ", "").strip()
            if k.startswith("JARVIS_SUPABASE_") and k not in os.environ:
                os.environ[k] = v.strip().strip('"').strip("'")
        return


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="KPI ボードの「担当に渡す」を拾って大佐へ1通出す（AI を呼ばない）")
    ap.add_argument("--apply", action="store_true", help="実際に出して、行に結果を書く（無ければ見るだけ）")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--orca", default=None, help="orca の場所（無ければ探す）")
    a = ap.parse_args(argv)

    _load_env_file()
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が未設定", file=sys.stderr)
        return 2
    from supabase import create_client

    sb = create_client(url, key)
    try:
        res = (sb.table(TABLE).select("id,row_id,title,value,href,created_at,handoff_tries")
               .eq("action", "handoff").eq("handoff_state", "pending").order("created_at").limit(a.limit).execute())
    except Exception as e:  # noqa: BLE001
        # 読めない事を「渡す物が無い」と扱わない
        print(f"{TABLE} を読めませんでした: {type(e).__name__}", file=sys.stderr)
        return 1
    rows = list(res.data or [])
    if not rows:
        print("渡す行はありません")
        return 0
    orca = a.orca or find_orca()
    if a.apply and not orca:
        print("orca が見つかりません（何も書いていません）", file=sys.stderr)
        return 1

    def write(row_id: Any, upd: dict[str, Any]) -> None:
        sb.table(TABLE).update(upd).eq("id", row_id).execute()

    n = run(rows, orca_sender(orca) if orca else (lambda s, b: None), write, apply=a.apply)
    print(f"見た {n['seen']}・出した {n['sent']}・次の回 {n['retry']}・渡せていない {n['failed']}" + ("" if a.apply else "（見るだけ。--apply で出す）"))
    return 1 if n["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
