#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""毎朝の見張り「記録の健康」（AI を呼ばない・Orca 定時実行の precheck 向け）。

見るもの（対象日 = 前日 JST）:
  1. 判断ログ owner_decisions の surface 別件数（前日・7日）。見張る surface が 0 件なら欠け
     （orca_item・orca_chat・commute_voice〈平日だけ〉・slack 系）
  2. Orca アイテムの松野さんの答えのうち、判断ログに無いもの（--apply なら自分で取り込み、detail に残す）
  3. 日記: obsidian_review_inbox で delivered の日記が Mac の保存先にあるか・Drive に上がったか
     （Drive = OGD プラグインの driveIdToPath に載っている。索引が読めない時だけ inbox ログの「OGD upload ok」で代える）
  4. 日記の中身: 直近30日の日記が Mac と Drive で同じ中身か（md5）。違う・確かめられないは欠け
     直近7日に日記が届いた日・届いていない日（書かない日もあるので、続けて届かない日数が
     3・7・14・21・28日になった朝だけ欠けとして知らせる）
  5. パートナーの用件の止まり（アイテム826・中身は scripts/jarvis_partner_matter.py の watch）。期限切れ・待ちが長い・
     本人の判断待ちだけを、社＋用件ごとに1回（フォローが無ければあと1回）出す。1〜4 とは別に動き、片方の失敗で止まらない
結果は integrity_checks に1項目1行で残す（--apply のとき）。是正ループ:
  - miss の行には担当ボット（surface から決める。分からなければ大佐）を owner_bot に入れる
  - 翌朝また同じ項目を見て、直っていれば前の miss 行に fixed_at を入れる
  - 2日続けて miss なら status=escalated（ダッシュボードで赤）
  - 既知の欠け（KNOWN_GAPS・本人が「直せない／直さない」と決めた物）は status=known で残す
    （赤にしない・precheck を起こさない・担当を付けない）。一覧から外せば翌朝からまた miss になる

出力と終了コード（scripts/jarvis_nightly_precheck_lib.py と同じ約束）:
  欠けあり → 一覧を出して 0（AI を起こす）／欠けなし → 何も出さず 1（黙る）／判定できない → 理由を出して 0
使い方:
  python3 scripts/jarvis_record_health_watch.py                 # dry-run（書かない・取り込まない）
  python3 scripts/jarvis_record_health_watch.py --apply         # 毎朝 7:10（Orca 定時実行の precheck）
  python3 scripts/jarvis_record_health_watch.py --diary-since 2026-11-24   # 日記をさかのぼって点検
  python3 scripts/jarvis_record_health_watch.py --only partners [--as-of 2026-01-16]   # パートナーだけ（--as-of は見るだけ）
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_owner_decision_log import _load_env_file, supabase_client  # noqa: E402

JST = timezone(timedelta(hours=9))
RUN, SKIP = 0, 1

# 【差し替え】見張る surface と担当ボット ------------------------------------------
COLONEL = "★000特命_シャア大佐"
WATCH_SURFACES: dict[str, dict[str, Any]] = {
    # name: {"match": 一致の仕方, "owner": 担当, "weekday_only": 平日だけ見る}
    "orca_item": {"match": "eq", "owner": COLONEL},
    "orca_chat": {"match": "eq", "owner": COLONEL},
    "commute_voice": {"match": "eq", "owner": COLONEL, "weekday_only": True},
    "slack*": {"match": "prefix", "owner": "300品質・タスク_ラス隊長"},
}
DIARY_OWNER = COLONEL
VAULT = Path.home() / "Documents/500_Obsidian_r1"
OGD_DATA_JSON = Path(".obsidian/plugins/google-drive-sync/data.json")
INBOX_LOG_DIR = Path.home() / "Library/Logs/jarvis_obsidian_review"
# 既知の欠け: scope（check_name の先頭）・date（対象の日）・理由・決めた日。足すだけ（消すと翌朝から miss に戻る）
KNOWN_GAPS: list[dict[str, str]] = [
    {"scope": "diary", "date": "2026-11-30",
     "reason": "松野さん覚えていない・テストと推定（テストの本文は Vault の外へ隔離済み。日記は無い）", "decided": "2026-12-08"},
]
# ------------------------------------------------------------------------------


@dataclass
class Check:
    name: str
    status: str  # ok / miss（escalated は保存時に決める）
    detail: str = ""
    metrics: dict = field(default_factory=dict)
    owner_bot: str | None = None
    auto_fixed: bool = False
    group: str = "records"


def jst_day_bounds(d: date) -> tuple[str, str]:
    start = datetime(d.year, d.month, d.day, tzinfo=JST)
    return start.isoformat(), (start + timedelta(days=1)).isoformat()


# 1. 判断ログ ---------------------------------------------------------------------

def fetch_surfaces(sb, start_iso: str, end_iso: str) -> list[dict]:
    rows: list[dict] = []
    off = 0
    while True:
        res = (sb.table("owner_decisions").select("surface,decided_at")
               .gte("decided_at", start_iso).lt("decided_at", end_iso)
               .order("decided_at").range(off, off + 999).execute())
        part = getattr(res, "data", None) or []
        rows.extend(part)
        if len(part) < 1000:
            return rows
        off += 1000


def day_of(iso: str) -> date:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(JST).date()


def surface_count(counter: Counter, name: str, match: str) -> int:
    if match == "prefix":
        p = name.rstrip("*")
        return sum(v for k, v in counter.items() if k.startswith(p))
    return counter.get(name, 0)


def decision_checks(rows: list[dict], target: date) -> list[Check]:
    day = Counter(r["surface"] for r in rows if day_of(r["decided_at"]) == target)
    week = Counter(r["surface"] for r in rows)
    zero = [name for name, cfg in WATCH_SURFACES.items()
            if surface_count(day, name, cfg["match"]) == 0
            and not (cfg.get("weekday_only") and target.weekday() >= 5)]
    out = [Check("owner_decisions:summary", "ok",
                 detail=f"{target.isoformat()} {sum(day.values())} 件・7日 {sum(week.values())} 件",
                 metrics={"target": target.isoformat(), "day": dict(day), "week": dict(week), "zero": zero})]
    for name, cfg in WATCH_SURFACES.items():
        if cfg.get("weekday_only") and target.weekday() >= 5:
            continue
        n_day, n_week = surface_count(day, name, cfg["match"]), surface_count(week, name, cfg["match"])
        ok = n_day > 0
        out.append(Check(f"owner_decisions:{name}", "ok" if ok else "miss",
                         detail=f"{target.isoformat()} {n_day} 件（7日 {n_week} 件）",
                         metrics={"day": n_day, "week": n_week}, owner_bot=None if ok else cfg["owner"]))
    return out


# 2. Orca アイテムの答え -------------------------------------------------------------

def orca_item_check(target: date, *, apply: bool, sync_fn: Callable[..., dict] | None = None) -> Check:
    if sync_fn is None:
        from jarvis_orca_item_decisions_sync import sync as sync_fn  # noqa: PLC0415
    try:
        # 見るだけ（数える）→ apply なら同じ範囲を取り込む
        seen = sync_fn(since=target.isoformat(), apply=False)
    except Exception as exc:  # noqa: BLE001
        return Check("orca_item:unrecorded", "miss", detail=f"判定できない: {exc}"[:300], owner_bot=COLONEL)
    missing = int(seen.get("new") or 0)
    metrics = {"answers": seen.get("candidates"), "unrecorded": missing, "since": target.isoformat()}
    if missing == 0:
        return Check("orca_item:unrecorded", "ok", detail=f"答え {seen.get('candidates')} 件・未記録 0", metrics=metrics)
    if not apply:
        return Check("orca_item:unrecorded", "miss", detail=f"未記録 {missing} 件（dry-run・取り込みは --apply）",
                     metrics=metrics, owner_bot=COLONEL)
    try:
        done = sync_fn(since=target.isoformat(), apply=True)
    except Exception as exc:  # noqa: BLE001
        return Check("orca_item:unrecorded", "miss", detail=f"未記録 {missing} 件・自動取り込み失敗: {exc}"[:300],
                     metrics=metrics, owner_bot=COLONEL)
    metrics["auto_inserted"] = done.get("inserted")
    return Check("orca_item:unrecorded", "ok", auto_fixed=True, metrics=metrics,
                 detail=f"未記録 {missing} 件 → 見張りが自動で取り込み {done.get('inserted')} 件")


# 3. 日記 -------------------------------------------------------------------------

def ogd_known_paths(vault: Path) -> set[str] | None:
    try:
        data = json.loads((vault / OGD_DATA_JSON).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return set((data.get("driveIdToPath") or {}).values())


_OGD_OK = re.compile(r"OGD upload ok \d+ note\(s\): (.+)$")


def ogd_logged_names(log_dir: Path) -> set[str]:
    names: set[str] = set()
    try:
        files = sorted(log_dir.glob("inbox_*.log"))
    except OSError:
        return names
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "OGD upload ok" not in text:
            continue
        for line in text.splitlines():
            m = _OGD_OK.search(line)
            if m:
                names.update(n.strip() for n in m.group(1).split(","))
    return names


def diary_checks(deliveries: Iterable[dict], *, vault: Path, known: set[str] | None,
                 logged: set[str]) -> list[Check]:
    out: list[Check] = []
    by_date: dict[str, list[str]] = {}
    for row in deliveries:
        rd = str(row.get("review_date") or "")
        if not re.fullmatch(r"20\d\d-\d\d-\d\d", rd) or rd.startswith("2099"):
            continue  # テスト行（2099-12-31 など）は見ない
        paths = [p for p in (row.get("saved_paths") or []) if isinstance(p, str)]
        if not paths:
            paths = [f"01_Journaling/★Journal/{rd[:7]}/{rd}.md"]
        # 同じ日に2本（YYYY-MM-DD_2.md）ある日は1項目にまとめる
        by_date.setdefault(rd, [])
        by_date[rd] += [p for p in paths if p not in by_date[rd]]
    for rd, paths in sorted(by_date.items()):
        mac_missing = [p for p in paths if not (vault / p).is_file()]
        out.append(Check(f"diary:{rd}:mac", "miss" if mac_missing else "ok",
                         detail=("Mac に無い: " + ", ".join(Path(p).name for p in mac_missing)) if mac_missing
                         else f"Mac にある {len(paths)} 件",
                         metrics={"review_date": rd, "paths": len(paths), "missing": len(mac_missing)},
                         owner_bot=DIARY_OWNER if mac_missing else None))
        # Drive の正は OGD の索引（retag が上げた時に書く）。索引が読めない時だけ inbox ログで代える
        if known is not None:
            drive_missing = [p for p in paths if p not in known]
        else:
            drive_missing = [p for p in paths if Path(p).name not in logged]
        once = [p for p in drive_missing if known is not None and Path(p).name in logged]
        why = "（ログでは一度上げたが、今の Drive 索引に無い）" if once else ""
        out.append(Check(f"diary:{rd}:drive", "miss" if drive_missing else "ok",
                         detail=("Drive に無い: " + ", ".join(Path(p).name for p in drive_missing) + why)
                         if drive_missing else f"Drive に上がった {len(paths)} 件",
                         metrics={"review_date": rd, "paths": len(paths), "missing": len(drive_missing),
                                  "ogd_index": known is not None},
                         owner_bot=DIARY_OWNER if drive_missing else None))
    return out


def fetch_deliveries(sb, *, delivered_since_iso: str, extra_dates: Iterable[str]) -> list[dict]:
    cols = "review_id,review_date,status,delivered_at,saved_paths"
    rows = (sb.table("obsidian_review_inbox").select(cols).eq("status", "delivered")
            .gte("delivered_at", delivered_since_iso).execute().data) or []
    extra = sorted(set(extra_dates) - {str(r.get("review_date")) for r in rows})
    if extra:
        rows += (sb.table("obsidian_review_inbox").select(cols).eq("status", "delivered")
                 .in_("review_date", extra).execute().data) or []
    return rows


# 名前を "diary:" で始めない（前の欠けの2つ目を日付として読む所があるため）
MATCH_NAME, WEEK_NAME = "diary_match:30d", "diary_week:7d"
# 続けて届かない日数がちょうどこの数になった朝だけ知らせる（毎朝くり返さない・2日続きの赤にもしない）
QUIET_ALERT_DAYS = (3, 7, 14, 21, 28)
MATCH_DAYS, MATCH_MAX, MATCH_JOBS, MATCH_TIMEOUT = 30, 60, 3, 25


def real_diaries(deliveries: Iterable[dict]) -> list[tuple[str, list[str]]]:
    """(日付, 保存先)。テスト行（2099 年）と既知の欠けは除く。"""
    out = []
    for row in deliveries:
        rd = str(row.get("review_date") or "")
        if not re.fullmatch(r"20\d\d-\d\d-\d\d", rd) or rd.startswith("2099") or known_gap(f"diary:{rd}:"):
            continue
        out.append((rd, [p for p in (row.get("saved_paths") or []) if isinstance(p, str)]))
    return out


def drive_compare(paths: list[str]) -> dict[str, str]:
    """path → ok（md5 一致）/ differ（違う・Drive に無い）/ missing（Mac に無い）。答えの無い path は入れない。

    retag の --dry-run（読むだけ）を分けて同時に走らせる。precheck 全体の上限が60秒のため。
    """
    script = Path(__file__).resolve().parent / "jarvis_obsidian_ogd_retag.py"

    def one(chunk: list[str]) -> str:
        try:
            return subprocess.run([sys.executable, str(script), "--dry-run", *chunk], capture_output=True, text=True,
                                  timeout=MATCH_TIMEOUT, check=False).stdout
        except (OSError, subprocess.TimeoutExpired):
            return ""

    chunks = [c for c in (paths[i::MATCH_JOBS] for i in range(MATCH_JOBS)) if c]
    if not chunks:
        return {}
    with ThreadPoolExecutor(len(chunks)) as pool:
        text = "\n".join(pool.map(one, chunks))
    marks = {"ok": "ok", "would-up": "differ", "missing": "missing"}
    out: dict[str, str] = {}
    for line in text.splitlines():
        head, _, rest = line.partition(" ")
        if head in marks and rest.strip() in paths:
            out[rest.strip()] = marks[head]
    return out


def diary_match_check(deliveries: Iterable[dict], *,
                      compare: Callable[[list[str]], dict[str, str]] = drive_compare) -> Check:
    found = {p for _, paths in real_diaries(deliveries) for p in paths}
    paths = sorted(found, key=lambda p: Path(p).name)[-MATCH_MAX:]
    result = compare(paths) if paths else {}
    groups = {"differ": [], "missing": [], "unread": []}
    for p in paths:
        if result.get(p) != "ok":
            groups[result.get(p, "unread")].append(Path(p).name)
    same = len(paths) - sum(map(len, groups.values()))
    words = {"differ": "Mac と Drive で違う", "missing": "Mac に無い", "unread": "確かめられない"}
    bad = [f"{words[k]} {len(v)} 件: " + ", ".join(v[:5]) + (" ほか" if len(v) > 5 else "")
           for k, v in groups.items() if v]
    return Check(MATCH_NAME, "miss" if bad else "ok",
                 detail=f"30日の日記 {len(paths)} 件のうち Mac と Drive が一致 {same} 件" + "".join(f"・{b}" for b in bad),
                 metrics={"files": len(paths), "same": same, **{k: len(v) for k, v in groups.items()}},
                 owner_bot=DIARY_OWNER if bad else None)


def diary_week_check(deliveries: Iterable[dict], target: date) -> Check:
    days = [(target - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    have = {rd for rd, _ in real_diaries(deliveries)}
    got, none = [d for d in days if d in have], [d for d in days if d not in have]

    def short(ds: list[str]) -> str:
        return "・".join(f"{int(d[5:7])}/{int(d[8:])}" for d in ds)

    last = max((d for d in have if d <= days[-1]), default=None)
    quiet = (target - date.fromisoformat(last)).days if last else None
    detail = f"7日のうち {len(got)} 日届いた" + (f"（届いていない日 {short(none)}）" if none else "")
    alert = quiet in QUIET_ALERT_DAYS
    if alert:
        detail += f"・{short([last])} の後 {quiet} 日続けて届いていない。書いた日があれば送信の失敗を調べる"
    return Check(WEEK_NAME, "miss" if alert else "ok", detail=detail, owner_bot=DIARY_OWNER if alert else None,
                 metrics={"received": got, "none": none, "last": last, "quiet_days": quiet})


# 保存と是正ループ ------------------------------------------------------------------

def known_gap(name: str, gaps: Iterable[dict[str, str]] | None = None) -> dict[str, str] | None:
    """check_name が既知の欠け（scope:date: で始まる）なら、その記録を返す。"""
    for g in KNOWN_GAPS if gaps is None else gaps:
        if name.startswith(f"{g['scope']}:{g['date']}:"):
            return g
    return None


def open_misses(sb, before: date) -> list[dict]:
    res = (sb.table("integrity_checks").select("id,check_date,check_name,status,owner_bot")
           .neq("check_group", "partners")  # パートナーの分は jarvis_partner_matter.watch が閉じる
           .in_("status", ["miss", "escalated"]).is_("fixed_at", "null")
           .lt("check_date", before.isoformat()).execute())
    return getattr(res, "data", None) or []


def plan_rows(checks: list[Check], prev_open: list[dict], today: date, now_iso: str) -> tuple[list[dict], list[int]]:
    """今日の行（escalated を決めた後）と、fixed_at を入れる前の行 id を返す。"""
    yesterday = (today - timedelta(days=1)).isoformat()
    open_by_name: dict[str, list[dict]] = {}
    for r in prev_open:
        open_by_name.setdefault(r["check_name"], []).append(r)
    rows, fixed = [], []
    checks = list({c.name: c for c in checks}.values())  # 同じ名前は1行（upsert が二度当たらないように）
    for c in checks:
        prior = open_by_name.get(c.name, [])
        status = c.status
        detail, metrics = c.detail, c.metrics
        gap = known_gap(c.name) if status == "miss" else None
        if gap:
            status = "known"
            detail = f"既知の欠け（{gap['reason']}・{gap['decided']} 決定）: {detail}"
            metrics = {**metrics, "known_gap": gap}
        if status == "miss" and any(str(r["check_date"]) == yesterday for r in prior):
            status = "escalated"
        if status == "ok":
            fixed.extend(int(r["id"]) for r in prior)
        rows.append({
            "check_date": today.isoformat(), "check_group": c.group, "check_name": c.name,
            "status": status, "detail": detail[:1000], "metrics": metrics,
            "owner_bot": None if status in ("ok", "known") else (
                c.owner_bot or next((r.get("owner_bot") for r in prior if r.get("owner_bot")), None)),
            "auto_fixed": c.auto_fixed, "updated_at": now_iso,
        })
    return rows, fixed


def save(sb, rows: list[dict], fixed_ids: list[int], now_iso: str) -> None:
    if rows:
        sb.table("integrity_checks").upsert(rows, on_conflict="check_date,check_name").execute()
    if fixed_ids:
        sb.table("integrity_checks").update({"fixed_at": now_iso, "updated_at": now_iso}).in_("id", fixed_ids).execute()


BAD = ("miss", "escalated")


def render(rows: list[dict], target: date) -> str:
    bad = [r for r in rows if r["status"] in BAD]
    head = f"記録の健康：欠け {len(bad)} 件（対象 {target.month}/{target.day}）"
    lines = [head]
    for r in bad:
        mark = "【2日続き】" if r["status"] == "escalated" else ""
        lines.append(f"- {mark}{r['check_name']}：{r['detail']}（担当 {r.get('owner_bot') or COLONEL}）")
    for r in rows:
        if r["status"] == "known":
            lines.append(f"- 既知（赤にしない）：{r['check_name']}：{r['detail']}")
    fixed = [r for r in rows if r.get("auto_fixed")]
    for r in fixed:
        lines.append(f"- 自動で直した：{r['check_name']}：{r['detail']}")
    return "\n".join(lines)


def partner_part(sb, now: datetime, *, apply: bool, verbose: bool = False) -> int:
    """パートナーの用件の止まり。失敗しても記録の健康の結果は変えない（知らせるだけ）。"""
    try:
        import jarvis_partner_matter as pm  # noqa: PLC0415
        text = pm.watch(sb, now, apply=apply)
    except Exception as exc:  # noqa: BLE001
        print(f"パートナーの止まり：判定できない（{type(exc).__name__}: {str(exc)[:200]}）")
        return RUN
    if text or verbose:
        print(text or "パートナーの止まり：知らせる物なし")
    return RUN if text else SKIP


def run(argv: list[str] | None = None, *, sb=None, sync_fn=None, now: datetime | None = None,
        partner_fn: Callable[..., int] = partner_part) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="integrity_checks に書き、アイテムの答えの漏れを取り込む")
    ap.add_argument("--date", default=None, help="対象日 YYYY-MM-DD（既定は前日 JST）")
    ap.add_argument("--diary-since", default=None, help="この日以降に delivered の日記も点検（さかのぼり）")
    ap.add_argument("--verbose", action="store_true", help="欠けが無くても要約を出す")
    ap.add_argument("--only", choices=["records", "partners"], default=None, help="片方だけ動かす")
    ap.add_argument("--as-of", default=None, help="パートナーをこの日として見る（書かない・--only partners と一緒に）")
    args = ap.parse_args(argv)
    now = now or datetime.now(JST)
    if args.as_of:
        if args.apply or args.only != "partners":
            ap.error("--as-of は --only partners の見るだけで使う")
        now = datetime.combine(date.fromisoformat(args.as_of), now.timetz())
    if sb is None:
        _load_env_file()
        sb = supabase_client()
    if sb is None:
        print("記録の健康：判定できない（Supabase の設定が読めない）")
        return RUN
    records = SKIP if args.only == "partners" else run_records(args, sb, sync_fn, now)
    partners = SKIP if args.only == "records" else partner_fn(sb, now, apply=args.apply, verbose=args.verbose)
    return RUN if RUN in (records, partners) else SKIP


def run_records(args: argparse.Namespace, sb, sync_fn, now: datetime) -> int:
    today = now.date()
    target = date.fromisoformat(args.date) if args.date else today - timedelta(days=1)
    try:
        week_start, _ = jst_day_bounds(target - timedelta(days=6))
        _, day_end = jst_day_bounds(target)
        checks = decision_checks(fetch_surfaces(sb, week_start, day_end), target)
        checks.append(orca_item_check(target, apply=args.apply, sync_fn=sync_fn))
        try:
            prev_open = open_misses(sb, today)
        except Exception:  # noqa: BLE001 — 表がまだ無い（migration 前）でも点検は続ける
            prev_open = []
        reopen_dates = [n.split(":")[1] for n in {r["check_name"] for r in prev_open} if n.startswith("diary:")]
        since_day = date.fromisoformat(args.diary_since) if args.diary_since else target
        deliveries = fetch_deliveries(sb, delivered_since_iso=jst_day_bounds(since_day)[0], extra_dates=reopen_dates)
        vault = VAULT.expanduser()
        checks += diary_checks(deliveries, vault=vault, known=ogd_known_paths(vault),
                               logged=ogd_logged_names(INBOX_LOG_DIR))
        recent = fetch_deliveries(sb, delivered_since_iso=jst_day_bounds(target - timedelta(days=MATCH_DAYS - 1))[0],
                                  extra_dates=())
        checks += [diary_match_check(recent), diary_week_check(recent, target)]
        checks.append(Check("diary:summary", "ok", detail=f"delivered {len(deliveries)} 件を点検",
                            metrics={"delivered": len(deliveries), "since": since_day.isoformat()}))
    except Exception as exc:  # noqa: BLE001
        print(f"記録の健康：判定できない（{type(exc).__name__}: {str(exc)[:200]}）")
        return RUN
    now_iso = now.isoformat()
    rows, fixed_ids = plan_rows(checks, prev_open, today, now_iso)
    if args.apply:
        try:
            save(sb, rows, fixed_ids, now_iso)
        except Exception as exc:  # noqa: BLE001
            print(f"記録の健康：integrity_checks に書けない（{type(exc).__name__}: {str(exc)[:160]}）")
            print(render(rows, target))
            return RUN
    bad = [r for r in rows if r["status"] in BAD]
    if bad or args.verbose:
        print(render(rows, target))
        if args.verbose:
            summary = next((r for r in rows if r["check_name"] == "owner_decisions:summary"), None)
            if summary:
                print(f"判断ログ {summary['detail']}・前日 {json.dumps(summary['metrics']['day'], ensure_ascii=False)}")
            for r in rows:
                if r["check_name"] in (MATCH_NAME, WEEK_NAME):
                    print(f"日記 {r['detail']}")
            if fixed_ids:
                print(f"直った前の欠け {len(fixed_ids)} 件に fixed_at")
            if not args.apply:
                print("（dry-run：integrity_checks には書いていない）")
    return RUN if bad else SKIP


if __name__ == "__main__":
    raise SystemExit(run())
