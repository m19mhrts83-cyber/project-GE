#!/usr/bin/env python3
"""やり取り4経路（Gmail・LINE・Chatwork・iMessage）の最新記録日を週1で点検する（AI なし）。

保存先（jarvis-dashboard の Supabase）から経路ごとの「最新の記録日」を読み、
config/yoritoori_route_freshness.yaml のしきい値を超えて空いた経路・読めない経路を #ops に出す。
全部正常でも1行「正常」を出す（黙って止まらない・共通ルール 62_ の 11）。

    python scripts/jarvis_yoritoori_route_freshness.py --dry-run   # 判定と投稿予定を表示（投稿しない）
    python scripts/jarvis_yoritoori_route_freshness.py --post      # #ops に投稿

読めなかった経路は「読めない」（unread）。0件（empty）とは分けて扱う。
終了コード: 0=点検できた（異常の有無は問わない）／1=設定が読めない・投稿に失敗
停止: JARVIS_YORITOORI_FRESHNESS_DISABLE=1
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Tuple
from zoneinfo import ZoneInfo

import yaml

REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config" / "yoritoori_route_freshness.yaml"
JST = ZoneInfo("Asia/Tokyo")
TITLE = "【100 4経路点検：やり取りの最新日を週1で見る】"
WEEKDAY = "月火水木金土日"

Fetcher = Callable[[dict[str, Any]], Tuple[Optional[datetime], str]]  # 3.9 でも読める書き方（実行時に評価される）


class Unreadable(Exception):
    """保存先を読めなかった（0件とは別）。"""


def parse_ts(v: Any) -> datetime | None:
    if v in (None, ""):
        return None
    s = str(v).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=JST)


def make_supabase_fetcher(cfg: dict[str, Any], env: dict[str, str] | None = None, timeout: int = 30) -> Fetcher:
    env = os.environ if env is None else env
    sb = cfg.get("supabase") or {}
    url = (env.get(str(sb.get("url_env") or "JARVIS_SUPABASE_URL")) or "").strip().rstrip("/")
    key = (env.get(str(sb.get("key_env") or "JARVIS_SUPABASE_SERVICE_ROLE_KEY")) or "").strip()

    def fetch(src: dict[str, Any]) -> tuple[datetime | None, str]:
        """(最新時刻, 注記)。0件は (None, "0件")。読めなければ Unreadable。"""
        if not url or not key:
            raise Unreadable("Supabase の鍵が未設定")
        col = str(src["column"])
        params: list[tuple[str, str]] = [("select", col)]
        params += [(str(k), str(v)) for k, v in (src.get("filters") or {}).items()]
        params += [(col, "not.is.null"), ("order", f"{col}.desc"), ("limit", "1")]
        req = urllib.request.Request(
            f"{url}/rest/v1/{src['table']}?{urllib.parse.urlencode(params)}",
            headers={"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                rows = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise Unreadable(f"HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise Unreadable(f"接続できない: {type(e).__name__}") from None
        except ValueError:
            raise Unreadable("応答が JSON でない") from None
        if not isinstance(rows, list):
            raise Unreadable("応答の形が違う")
        if not rows:
            return None, "0件"
        t = parse_ts(rows[0].get(col))
        if t is None:
            raise Unreadable("時刻の形が違う")
        return t, ""

    return fetch


def evaluate(cfg: dict[str, Any], now: datetime, fetch: Fetcher) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for route in cfg.get("routes") or []:
        for src in route.get("sources") or []:
            row = {
                "route": route["id"],
                "route_label": route.get("label", route["id"]),
                "id": src["id"],
                "label": src.get("label", src["id"]),
                "max_age_days": float(src["max_age_days"]),
                "action": src.get("action", ""),
                "last": None,
                "age_days": None,
            }
            try:
                t, note = fetch(src)
            except Unreadable as e:
                row.update(status="unread", why=str(e))
            except Exception as e:  # noqa: BLE001 — 1経路の失敗で他を止めない。本文に秘密が混ざりうるので型名だけ
                row.update(status="unread", why=f"確認不能: {type(e).__name__}")
            else:
                if t is None:
                    row.update(status="empty", why=note or "0件")
                else:
                    age = (now - t).total_seconds() / 86400
                    row.update(
                        last=t,
                        age_days=age,
                        status="stale" if age > row["max_age_days"] else "ok",
                        why="",
                    )
            rows.append(row)
    return rows


def _d(t: datetime) -> str:
    return t.astimezone(JST).strftime("%m/%d").lstrip("0").replace("/0", "/")


def route_latest(rows: list[dict[str, Any]]) -> list[tuple[str, datetime | None]]:
    """経路ごとの最新記録日（読めた source の最大）。経路の並びは設定どおり。"""
    out: dict[str, tuple[str, datetime | None]] = {}
    for r in rows:
        label, cur = out.get(r["route"], (r["route_label"], None))
        t = r["last"]
        if t is not None and (cur is None or t > cur):
            cur = t
        out[r["route"]] = (label, cur)
    return list(out.values())


def next_run(now: datetime) -> datetime:
    """次の定時（月曜 09:00 JST）。"""
    j = now.astimezone(JST)
    days = (0 - j.weekday()) % 7
    cand = j.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=days)
    if cand <= j:
        cand += timedelta(days=7)
    return cand


def build_message(rows: list[dict[str, Any]], now: datetime) -> str:
    nxt = next_run(now)
    nxt_s = f"{_d(nxt)}({WEEKDAY[nxt.weekday()]})9:00"
    latest = "・".join(f"{lab} {_d(t) if t else '—'}" for lab, t in route_latest(rows))
    bad = [r for r in rows if r["status"] != "ok"]
    if not bad:
        return f"{TITLE}✅済 正常（最新 {latest}）｜件:—｜次:{nxt_s}"
    has_red = any(r["status"] in ("stale", "empty") for r in bad)
    head = "🔴止まった" if has_red else "🟡途中"
    lines = [f"{TITLE}{head} {len(bad)}/{len(rows)}か所｜件:—｜次:担当が確認・{nxt_s}"]
    for r in bad:
        if r["status"] == "stale":
            lines.append(
                f"🔴 {r['label']}: 最新 {_d(r['last'])}（{r['age_days']:.0f}日空き・上限{r['max_age_days']:.0f}日）"
            )
        elif r["status"] == "empty":
            lines.append(f"🔴 {r['label']}: 記録0件")
        else:
            lines.append(f"🟡 {r['label']}: 読めない（{r['why']}）")
        if r["action"]:
            lines.append(f"　まず: {r['action']}")
    lines.append(f"最新: {latest}")
    return "\n".join(lines)


def print_table(rows: list[dict[str, Any]]) -> None:
    for r in rows:
        last = r["last"].astimezone(JST).strftime("%Y-%m-%d") if r["last"] else "-"
        age = f"{r['age_days']:.1f}d" if r["age_days"] is not None else "-"
        print(f"{r['status'].upper():6} {r['id']:20} last={last} age={age:>7} max={r['max_age_days']:.0f}d {r['why']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="判定と投稿予定を表示（投稿しない）")
    ap.add_argument("--post", action="store_true", help="#ops に投稿")
    ap.add_argument("--config", default=str(CONFIG))
    args = ap.parse_args(argv)
    if os.environ.get("JARVIS_YORITOORI_FRESHNESS_DISABLE") == "1":
        print("yoritoori route freshness: disabled")
        return 0
    try:
        cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        print(f"設定が読めない: {type(e).__name__}", file=sys.stderr)
        return 1

    now = datetime.now(timezone.utc)
    rows = evaluate(cfg, now, make_supabase_fetcher(cfg))
    print_table(rows)
    msg = build_message(rows, now)
    print("--- 投稿文 ---\n" + msg)
    if args.dry_run or not args.post:
        return 0
    r = subprocess.run(
        [
            sys.executable, str(REPO / "scripts" / "jarvis_slack_webhook_post.py"),
            "--channel", "ops", "--agent", "100", "--text", msg,
        ],
        cwd=REPO,
    )
    if r.returncode != 0:
        print(f"投稿に失敗: exit={r.returncode}", file=sys.stderr)
    return 0 if r.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
