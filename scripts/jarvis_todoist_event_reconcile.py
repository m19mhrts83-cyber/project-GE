#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""58_ 段階3: Todoist イベントの日1回の補完照合（Webhook の取りこぼしだけ拾う）。

正本: docs/AIエージェントチーム/58_自律化_4合図共通仕様とTodoistイベント検知_草案_20261112.md
設定: config/todoist_event_reconcile.yaml（種別・間隔・トークンの環境変数名）

- Todoist の活動ログ（/api/v1/activities）を前回の続きから読み、
  todoist_webhook_events に同じ event_id が無いものだけを行として足す。
  足した行は status=new なので、317 L1（段階2）がいつもどおり取って処理する（新しい処理経路は作らない）
- 足した行の印: delivery_id = reconcile:<活動ログID>、event_data_extra.source = reconcile
  （delivery_id は UNIQUE なので、同じ取りこぼしを2回足さない）
- item:completed は同じタスクを再完了しうるので、同じ event_id でも時刻が1時間以上離れていれば別件
- 読取に失敗した回は「取りこぼし0件」と扱わない: 何も足さず、照合済みの範囲も進めない。#ops に1通
- 新しい定期実行は足さない。317（jarvis_comment_dispatch.py）の Mac の回に --if-due で呼ぶ
  （前回から min_interval_hours 未満なら何もしない＝日1回。夜間は 317 自体が動かない）

止める: JARVIS_TODOIST_EVENT_RECONCILE_DISABLE=1

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_event_reconcile.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_event_reconcile.py --apply --if-due
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_todoist_event_lifecycle import DEDUPE_WINDOW, parse_ts  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO / "config" / "todoist_event_reconcile.yaml"
API = "https://api.todoist.com/api/v1"
META_KEY = "todoist_event_reconcile_last"
LOG = "📎 Todoist補完照合"

DEFAULTS: dict[str, Any] = {
    "event_names": ["note:added", "item:completed"],
    "token_env": "TODOIST_API_TOKEN_OWNER",
    "min_interval_hours": 20,
    "first_lookback_hours": 26,
    "overlap_minutes": 60,
    "settle_minutes": 30,
    "max_lookback_days": 7,
    "max_insert": 50,
}

# Webhook の event_name → 活動ログの (object_type, event_type)
ACTIVITY_OF = {
    "note:added": ("note", "added"),
    "item:completed": ("item", "completed"),
}

SbReq = Callable[..., Any]
TodoistGet = Callable[[str, dict[str, Any]], Any]


def disabled() -> bool:
    return (os.environ.get("JARVIS_TODOIST_EVENT_RECONCILE_DISABLE") or "").strip() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    cfg = dict(DEFAULTS)
    if not path.is_file():
        return cfg
    try:
        import yaml  # type: ignore
    except ImportError:
        return cfg
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if k in DEFAULTS and v is not None})
    unknown = [e for e in cfg["event_names"] if e not in ACTIVITY_OF]
    if unknown:
        raise SystemExit(f"ERROR: 照合できない種別: {unknown}（対応: {sorted(ACTIVITY_OF)}）")
    return cfg


# --- 前回の記録（sync_meta） ---------------------------------------------------


def read_last(sb: SbReq) -> dict[str, Any]:
    """前回の記録。無ければ {}。読取失敗は例外のまま上げる（「記録なし」と扱わない）。"""
    rows = sb("GET", f"sync_meta?key=eq.{urllib.parse.quote(META_KEY)}&select=value")
    if not rows:
        return {}
    raw = rows[0].get("value")
    if isinstance(raw, dict):
        return raw
    try:
        val = json.loads(str(raw or ""))
    except ValueError:
        raise ValueError("前回の記録が読めない")  # noqa: B904
    if not isinstance(val, dict):
        raise ValueError("前回の記録が読めない")
    return val


def write_last(sb: SbReq, value: dict[str, Any], now: datetime) -> None:
    sb(
        "POST",
        "sync_meta?on_conflict=key",
        body=[{"key": META_KEY, "value": json.dumps(value, ensure_ascii=False), "updated_at": _iso(now)}],
        prefer="resolution=merge-duplicates,return=minimal",
    )


def is_due(last: dict[str, Any], cfg: dict[str, Any], now: datetime) -> bool:
    ran = parse_ts(last.get("ran_at"))
    if ran is None:
        return True
    return now - ran >= timedelta(hours=float(cfg["min_interval_hours"]))


def window(last: dict[str, Any], cfg: dict[str, Any], now: datetime) -> tuple[datetime, datetime]:
    """照合する範囲 [since, until)。前回の続きから（重ねて）、直近の settle 分は見ない。"""
    until = now - timedelta(minutes=float(cfg["settle_minutes"]))
    prev = parse_ts(last.get("until"))
    if prev is not None:
        since = prev - timedelta(minutes=float(cfg["overlap_minutes"]))
    else:
        since = now - timedelta(hours=float(cfg["first_lookback_hours"]))
    floor = now - timedelta(days=float(cfg["max_lookback_days"]))
    return max(since, floor), until


# --- Todoist 活動ログ -----------------------------------------------------------


def make_todoist_get(token: str) -> TodoistGet:
    def get(path: str, params: dict[str, Any]) -> Any:
        url = f"{API}{path}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=45) as r:
            return json.loads(r.read().decode("utf-8"))

    return get


def fetch_activities(
    tget: TodoistGet, event_name: str, since: datetime, until: datetime, *, max_pages: int = 20
) -> list[dict[str, Any]]:
    obj, ev = ACTIVITY_OF[event_name]
    params: dict[str, Any] = {
        "object_type": obj,
        "event_type": ev,
        "date_from": _iso(since),
        "date_to": _iso(until),
        "limit": 100,
    }
    out: list[dict[str, Any]] = []
    for _ in range(max_pages):
        data = tget("/activities", params) or {}
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise ValueError("活動ログの形が読めない")
        out += [r for r in data["results"] if isinstance(r, dict)]
        cur = data.get("next_cursor")
        if not cur:
            return out
        params = {**params, "cursor": cur}
    raise ValueError(f"活動ログが {max_pages} ページを超えた（範囲を狭めて取り直す）")


def event_id_of(event_name: str, act: dict[str, Any]) -> str:
    """段階1の生成列と同じ形: todoist:<event_name>:<event_data.id>。"""
    return f"todoist:{event_name}:{act.get('object_id')}"


def to_row(event_name: str, act: dict[str, Any]) -> dict[str, Any]:
    """Webhook と同じ読み方（jarvis_todoist_webhook_handle._summarize）で読める行にする。"""
    extra = act.get("extra_data") if isinstance(act.get("extra_data"), dict) else {}
    uid = str(act.get("initiator_id") or "")
    data: dict[str, Any] = {
        "id": str(act.get("object_id") or ""),
        "project_id": act.get("parent_project_id"),
        "content": str(extra.get("content") or ""),
    }
    if event_name == "note:added":
        data["item_id"] = act.get("parent_item_id")
        data["posted_uid"] = uid
    else:
        data["checked"] = True
    return {
        "delivery_id": f"reconcile:{act.get('id')}",
        "event_name": event_name,
        "event_data": data,
        "event_data_extra": {
            "source": "reconcile",
            "activity_id": str(act.get("id") or ""),
            "event_date": act.get("event_date"),
        },
        "initiator": {"id": uid} if uid else None,
    }


# --- 照合 -----------------------------------------------------------------------


def existing_by_event_id(sb: SbReq, event_ids: list[str]) -> dict[str, list[datetime]]:
    out: dict[str, list[datetime]] = {}
    for i in range(0, len(event_ids), 40):
        chunk = event_ids[i : i + 40]
        quoted = ",".join('"' + e.replace('"', "") + '"' for e in chunk)
        rows = sb(
            "GET",
            "todoist_webhook_events?select=event_id,created_at"
            f"&event_id=in.({urllib.parse.quote(quoted, safe=',')})",
        )
        for r in rows or []:
            ts = parse_ts(r.get("created_at"))
            if ts is not None:
                out.setdefault(str(r.get("event_id")), []).append(ts)
    return out


def is_missing(event_name: str, act: dict[str, Any], have: dict[str, list[datetime]]) -> bool:
    seen = have.get(event_id_of(event_name, act)) or []
    if not seen:
        return True
    win = DEDUPE_WINDOW.get(event_name)
    if win is None:
        return False
    at = parse_ts(act.get("event_date"))
    if at is None:
        return False  # 時刻が読めなければ足さない（二重処理より取りこぼし側に倒す）
    return all(abs(s - at) > win for s in seen)


def reconcile(
    sb: SbReq,
    tget: TodoistGet,
    cfg: dict[str, Any],
    *,
    since: datetime,
    until: datetime,
    apply: bool,
) -> dict[str, Any]:
    """取りこぼしを探して（apply なら）足す。返り値は記録用の集計。"""
    found: dict[str, int] = {}
    missing: list[tuple[str, dict[str, Any]]] = []
    for name in cfg["event_names"]:
        acts = fetch_activities(tget, name, since, until)
        found[name] = len(acts)
        if not acts:
            continue
        have = existing_by_event_id(sb, sorted({event_id_of(name, a) for a in acts}))
        missing += [(name, a) for a in acts if a.get("object_id") and is_missing(name, a, have)]

    missing.sort(key=lambda x: str(x[1].get("event_date") or ""))
    cap = int(cfg["max_insert"])
    take, rest = missing[:cap], missing[cap:]
    # 上限を超えた分は次の回へ: 照合済みの範囲を、残した最初の1件の手前で止める
    covered = until
    if rest:
        first_rest = parse_ts(rest[0][1].get("event_date"))
        if first_rest is not None:
            covered = min(until, first_rest - timedelta(seconds=1))

    inserted = 0
    if apply and take:
        sb(
            "POST",
            "todoist_webhook_events?on_conflict=delivery_id",
            body=[to_row(n, a) for n, a in take],
            prefer="resolution=ignore-duplicates,return=minimal",
        )
        inserted = len(take)
    by_name: dict[str, int] = {}
    for n, _ in missing:
        by_name[n] = by_name.get(n, 0) + 1
    return {
        "since": _iso(since),
        "until": _iso(covered),
        "found": found,
        "missing": by_name,
        "inserted": inserted,
        "deferred": len(rest),
    }


def build_ops_text(*, error: str = "", summary: dict[str, Any] | None = None) -> str:
    """#ops 1通（41_: 先頭1行で分かる・1項目2行以内）。本文・人名は載せない。"""
    if error:
        return "\n".join(
            [
                "【ops】317 Todoist補完照合 失敗",
                "",
                f"・{' '.join(error.split())[:120]}",
                "",
                "次: 照合済みの範囲は進めていない。明日の回で同じ範囲から読み直す",
            ]
        )
    s = summary or {}
    return "\n".join(
        [
            f"【ops】317 Todoist補完照合 取りこぼし多め（上限 {s.get('inserted')}件を追加）",
            "",
            f"・残り {s.get('deferred')}件は次の回へ",
            "　Webhook（Vercel）が止まっていないか確認",
        ]
    )


def _post_ops(text: str) -> int:
    post = Path(__file__).resolve().parent / "jarvis_slack_webhook_post.py"
    r = subprocess.run(
        [
            sys.executable,
            str(post),
            "--channel",
            "ops",
            "--username",
            "317 コメント起動",
            "--agent",
            "317",
            "--signal",
            "red",
            "--text",
            text,
        ],
        timeout=60,
    )
    return int(r.returncode)


def run(
    sb: SbReq,
    tget: TodoistGet | None,
    cfg: dict[str, Any],
    *,
    apply: bool,
    if_due: bool,
    now: datetime,
    post_ops: Callable[[str], Any] = _post_ops,
    log: Callable[[str], None] = print,
) -> int:
    try:
        last = read_last(sb)
    except Exception as exc:  # noqa: BLE001
        # 記録が読めない回は「初回」と扱わない（範囲を取り違えて二重に足さない）
        log(f"{LOG}: 前回の記録の読取失敗 → この回は見送り: {exc}")
        return 1
    if if_due and not is_due(last, cfg, now):
        log(f"{LOG}: まだ（前回 {last.get('ran_at')}）")
        return 0
    if tget is None:
        log(f"{LOG}: {cfg['token_env']} 未設定 → 見送り")
        return 0
    since, until = window(last, cfg, now)
    try:
        summary = reconcile(sb, tget, cfg, since=since, until=until, apply=apply)
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"
        log(f"{LOG}: FAIL {err}")
        if apply:
            # 範囲（until）は前回のまま。ran_at だけ進めて、#ops の連投と5分ごとの再試行を防ぐ
            try:
                write_last(sb, {**last, "ran_at": _iso(now), "last_error": f"{_iso(now)} {err}"[:300]}, now)
            except Exception as exc2:  # noqa: BLE001
                log(f"{LOG}: 記録の保存失敗: {exc2}")
            try:
                post_ops(build_ops_text(error=err))
            except Exception as exc3:  # noqa: BLE001
                log(f"{LOG}: #ops 投稿失敗: {exc3}")
        return 1
    log(f"{LOG}: {json.dumps(summary, ensure_ascii=False)}{'' if apply else '（dry-run・何も足していない）'}")
    if not apply:
        return 0
    write_last(sb, {**summary, "ran_at": _iso(now), "last_error": None}, now)
    if summary["deferred"]:
        try:
            post_ops(build_ops_text(summary=summary))
        except Exception as exc:  # noqa: BLE001
            log(f"{LOG}: #ops 投稿失敗: {exc}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true", help="取りこぼしを数えるだけ（足さない・記録しない）")
    g.add_argument("--apply", action="store_true", help="取りこぼしを todoist_webhook_events に足す")
    ap.add_argument("--if-due", action="store_true", help="前回から min_interval_hours 未満なら何もしない")
    args = ap.parse_args()

    if disabled():
        print(f"{LOG}: disabled")
        return 0
    cfg = load_config()
    from jarvis_todoist_webhook_handle import _sb_req  # 接続設定は 317 と同じ

    tok = (os.environ.get(str(cfg["token_env"])) or "").strip()
    return run(
        _sb_req,
        make_todoist_get(tok) if tok else None,
        cfg,
        apply=args.apply,
        if_due=args.if_due,
        now=datetime.now(timezone.utc),
    )


if __name__ == "__main__":
    raise SystemExit(main())
