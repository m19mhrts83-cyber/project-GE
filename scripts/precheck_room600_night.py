#!/usr/bin/env python3
"""定時「600室 夜の材料(#ai-hub・21:30)」の事前チェック（アイテム484）。AI を呼ばない・外へ送らない・何も書かない。

300室版（scripts/jarvis_room300_nightly_precheck.py）と同じ考えで、🔴止まった・🙏頼む が出そうな晩だけ起こす。
300室版は 315-B・318 など300室の元だけを見るので共用できない。600室の元はこの台本で読む。

起こす理由（どれか1つで起こす。手順の正は ~/.orca/bots/600-bl/skills/night-material/SKILL.md）:
  friday       金曜（JST）。同じ定時が週次の生存確認をもう1通出すため、毎週必ず起こす
  red_watch    🔴即時通知の見張り（jarvis_600_red_alert_precheck.py status）:
               最後の実行が --hb-max-age-min 分より前／result が failed・partial／source_errors／
               知らせ漏れ（open_unnotified）／再提示の止まり（stuck_offers）
  red_open     控え（ledger）に未解消の🔴（open）がある
  needs_decision  613 の名簿外の要判断（zaim_bank_sync.json の off_list.needs_decision）が1以上
  stale:<名前> 状態ファイルが周期を過ぎて古い（週次ファイル=8日・日次の物=3日。--max-age-days で変える）
読めない元は error に名前を出して起こす（読めないことを正常と扱わない）。

終了コード: 0=AI を起こす 1=見送り（何も出さない晩）
最後の行: seen=<読めた元の数> new=<起こす理由の数> [reasons=...] [error=...]
標準ライブラリのみ。60秒以内（status は40秒で打ち切る）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
REPO = Path(__file__).resolve().parents[1]
STATE = REPO / ".jarvis_state"
RED_ALERT = REPO / "scripts" / "jarvis_600_red_alert_precheck.py"
FIRST_FRIDAY = date(2026, 12, 4)
# 状態ファイルと、古いとみなす日数（SKILL の「読むもの」と 12/19 の決まり: 週次ファイルは8日）
FRESHNESS = {
    "611_ai_usage_weekly": ("ai_usage_weekly.json", 8),
    "618_portfolio_weekly": ("portfolio_weekly.json", 8),
    "612_billing_monthly": ("billing_monthly.json", 3),
    "616_card_debit_watch": ("card_debit_watch.json", 3),
}
TIMEOUT_SEC = 40


def red_watch_status(script: Path = RED_ALERT) -> dict:
    r = subprocess.run([sys.executable, str(script), "status"], capture_output=True, text=True,
                       timeout=TIMEOUT_SEC, cwd=str(REPO))
    d = json.loads(r.stdout)
    if not isinstance(d, dict) or "heartbeat" not in d or "ledger" not in d:
        raise ValueError("status の形が違う")
    return d


def _parse(ts) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=JST)


def check_red_watch(st: dict, now: datetime, hb_max_age_min: float) -> list[str]:
    hb, led = st.get("heartbeat") or {}, st.get("ledger") or {}
    out = []
    last = _parse(hb.get("last_run_at")) if hb.get("last_run_at") else None
    if last is None or (now - last).total_seconds() / 60 > hb_max_age_min:
        out.append("red_watch_stale")
    if hb.get("result") in ("failed", "partial") or not hb.get("result"):
        out.append("red_watch_failed")
    if hb.get("source_errors"):
        out.append("red_watch_source_errors")
    if int(hb.get("open_unnotified") or 0) or int(led.get("open_unnotified") or 0):
        out.append("red_unnotified")
    if hb.get("stuck_offers"):
        out.append("red_stuck_offers")
    if int(led.get("open") or 0):
        out.append("red_open")
    return out


def run(*, now: datetime | None = None, state_dir: Path = STATE, status_fn=red_watch_status,
        hb_max_age_min: float = 70, max_age_days: dict | None = None) -> tuple[str, int]:
    now = now or datetime.now(JST)
    days = {k: v[1] for k, v in FRESHNESS.items()}
    days.update(max_age_days or {})
    seen, reasons, errors = 0, [], []
    jst = now.astimezone(JST)
    if jst.weekday() == 4 and jst.date() >= FIRST_FRIDAY:
        reasons.append("friday")
    try:
        reasons += check_red_watch(status_fn(), now, hb_max_age_min)
        seen += 1
    except Exception:  # noqa: BLE001
        errors.append("red_watch")
    try:
        zs = json.loads((state_dir / "zaim_bank_sync.json").read_text(encoding="utf-8"))
        nd = zs["off_list"]["needs_decision"]
        seen += 1
        if int(nd) >= 1:
            reasons.append("needs_decision")
    except Exception:  # noqa: BLE001
        errors.append("613_zaim_bank_sync")
    for name, (fname, _) in FRESHNESS.items():
        p = state_dir / fname
        try:
            age = (now.timestamp() - p.stat().st_mtime) / 86400
        except OSError:
            errors.append(name)
            continue
        seen += 1
        if age > days[name]:
            reasons.append(f"stale:{name}")
    line = f"seen={seen} new={len(reasons) + len(errors)}"
    if reasons:
        line += " reasons=" + ",".join(reasons)
    if errors:
        line += " error=" + ",".join(errors)
    return line, 0 if (reasons or errors) else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="600室 夜の材料の事前チェック")
    ap.add_argument("--hb-max-age-min", type=float, default=70,
                    help="🔴即時通知の見張りの最後の実行が、これより前なら起こす（既定70分）")
    ap.add_argument("--max-age-days", action="append", default=[], metavar="名前=日数",
                    help="状態ファイルの古さの線を変える（例 612_billing_monthly=5）")
    a = ap.parse_args(argv)
    over = {}
    for s in a.max_age_days:
        k, _, v = s.partition("=")
        if k not in FRESHNESS or not v:
            ap.error(f"--max-age-days の名前は {', '.join(FRESHNESS)}")
        over[k] = float(v)
    try:
        line, code = run(hb_max_age_min=a.hb_max_age_min, max_age_days=over)
    except Exception as e:  # noqa: BLE001  判定できない＝起こす
        line, code = f"seen=0 new=0 error={type(e).__name__}", 0
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
