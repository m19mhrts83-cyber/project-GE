#!/usr/bin/env python3
"""オプチャ: 登録済みスレッドの週1巡回（通知に出ない返信の取りこぼし対策・2026-12-08 松野さん決定）。

毎日の回（launchd/openchat_md_db_sync_runner.sh）は、メインに出る「新着ありスレッド」通知が
あったスレッドだけ追い取りする。通知に出ない古いスレッドへの返信は取れず、30日たつと取り直せない。
ここでは登録済みスレッドを少しずつ順番に回し、差分同期位置（sync_token）から続きを取る。

  - 取得は毎日の回と同じ道具: `./run_patch.sh chrline_open_chat_to_md.py --threads-only --thread-mids-from`
    （スレッドの登録追加はしない。--init / --reset-continuation は付けない。401 でも同期位置を空にしない）
  - 毎日の回と同じロック（openchat-ops/daily.lock）を取る。取れなければ何もしない（同時に走らせない）
  - 常時監視は毎日の回と同じ手順で一時停止し、成功・失敗を問わず戻して実プロセスまで確かめる
  - 再ログインの印があれば LINE に触らず「止まった」記録だけ残す（QR ログインはしない）
  - Mac版LINE が起動中なら何もしない
  - 直近3日に通知が出たスレッドは毎日の回が取るので除く → 今回の追記件数＝通知に出ていなかった返信
  - 毎日の回の route 別健全性（夜の点検 N6 が鮮度を見る）は書き換えない（--no-route-health）
  - 結果は openchat-ops/thread_rotation_health.json（夜の点検 N8 が読む）。件数だけで、本文・部屋名・人名は残さない

  python3 scripts/jarvis_openchat_thread_rotation.py --plan            # 選ぶだけ（LINE に触らない）
  python3 scripts/jarvis_openchat_thread_rotation.py --max-threads 5   # 試し（少数本で1回）
  python3 scripts/jarvis_openchat_thread_rotation.py                   # 本番（launchd 週1）

終了コード: 0=完了 / 1=失敗 / 3=再ログインが必要で止めた / 75=ほかの回が実行中・Mac版LINE起動中で見送り
"""
from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import signal
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ==== 【差し替え】週1巡回の設定はここだけ（夜の点検もここを読む） ====
MAX_THREADS_PER_RUN = 150  # 1回に回すスレッドの上限（LINE への読み取り量の上限）
INTERVAL_DAYS = 7  # launchd の間隔（週1）。一巡日数の計算に使う
RETENTION_DAYS = 30  # LINE で取り直せる期間（松野さんの前提）
CYCLE_TARGET_DAYS = 21  # 一巡はこれ以下を目標（30日を十分下回る）
ACTIVE_DAYS = 30  # 毎日の回がこの日数以内に取った＝「動きのあった」スレッドとして優先
HOT_SHARE = 0.6  # 1回の本数のうち「動きのあった」スレッドに使う上限の割合（必要な分だけ使い、残りは静かなスレッドへ）
MAX_THREAD_PAGES = 2  # 1スレッドで読むページ数の上限（同期位置からの続き）
STAGE_TIMEOUT_SEC = 3600  # 取得の段の打ち切り
HOME = Path.home()
GIT_REPOS = HOME / "git-repos"  # launchd が動く main checkout（--repo-root で上書き）
OPS_STATE = HOME / ".local" / "share" / "jarvis" / "openchat-ops"
LOCK_FILE = OPS_STATE / "daily.lock"  # 毎日の回（jarvis_openchat_daily_runtime.py）と共有
ROTATION_STATE = OPS_STATE / "thread_rotation_state.json"
ROTATION_HEALTH = OPS_STATE / "thread_rotation_health.json"
ROTATION_HISTORY = OPS_STATE / "thread_rotation_history.jsonl"
LOG_DIR = HOME / "Library" / "Logs" / "jarvis_openchat_sync"
RELOGIN_MARKER_NAMES = ("watch_relogin_required.json", "NEEDS_RELOGIN.txt", "WATCH_RESUME_FAILED.txt")
# 夜の点検（scripts/jarvis_night_precheck_openchat.py の N8）の閾値
NIGHT_YELLOW_DAYS = INTERVAL_DAYS + 1  # 前回の成功からこれ以上 → 黄
NIGHT_RED_DAYS = INTERVAL_DAYS * 2 + 1  # 2回続けて動いていない → 赤
# ==== 差し替えここまで ====

CLOSED_STATUSES = frozenset({"closed", "deleted", "join_denied"})  # chrline_open_chat_to_md と同じ
ACTIVE_THREADS_KEEP_DAYS = 3  # chrline_open_chat_to_md.ACTIVE_THREADS_KEEP_DAYS と同じ
JST = timezone(timedelta(hours=9))


def relogin_markers(repo: Path) -> list[Path]:
    logs = HOME / "Library" / "Logs" / "line_open_chat"
    return [logs / RELOGIN_MARKER_NAMES[0], logs / RELOGIN_MARKER_NAMES[1],
            repo / "line_unofficial_poc" / ".line_auth" / RELOGIN_MARKER_NAMES[2]]


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat()


def _parse(raw) -> datetime | None:
    if not raw:
        return None
    try:
        t = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _read_json(path: Path) -> dict:
    try:
        v = json.loads(path.read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


# ---- 選ぶ（純粋関数・テスト対象） ----


def eligible_threads(routes: list[dict], streams: dict, active: dict, now: datetime) -> list[dict]:
    """登録済みで、閉鎖・削除されておらず、直近3日に通知が出ていないスレッド。

    戻り値の各要素: route_id / thread_mid / stream_key / order（YAML 内の位置。大きいほど新しく登録）/
    last_ok_at（毎日の回か巡回が最後に取れた時刻）
    """
    cutoff = now - timedelta(days=ACTIVE_THREADS_KEEP_DAYS)
    recent: set[tuple[str, str]] = set()
    for rid, mids in (active.get("routes") or {}).items():
        if isinstance(mids, dict):
            for mid, at in mids.items():
                t = _parse(at)
                if t is not None and t >= cutoff:
                    recent.add((str(rid), str(mid)))
    out = []
    for r in routes:
        rid = str(r.get("id") or "")
        chat = str(r.get("square_chat_mid") or "")
        if not rid or not chat or r.get("include_threads") is False:
            continue
        for order, mid in enumerate(r.get("thread_mids") or []):
            mid = str(mid or "")
            if not mid or (rid, mid) in recent:
                continue
            key = f"{chat}::thread::{mid}"
            health = (streams.get(key) or {}).get("health") or {}
            if str(health.get("status") or "") in CLOSED_STATUSES:
                continue
            out.append({"route_id": rid, "thread_mid": mid, "stream_key": key, "order": order,
                        "last_ok_at": health.get("last_ok_at")})
    return out


def is_active(item: dict, visit: dict | None, now: datetime) -> bool:
    """「動きのあった」スレッド: 巡回で新着が見つかった、または毎日の回が最近取った（巡回より後に）。"""
    since = now - timedelta(days=ACTIVE_DAYS)
    visit = visit or {}
    found = _parse(visit.get("last_new_at"))
    if found is not None and found >= since:
        return True
    ok = _parse(item.get("last_ok_at"))
    if ok is None or ok < since:
        return False
    visited = _parse(visit.get("last_visit_at"))
    # 巡回自身も last_ok_at を更新するので、巡回の後に毎日の回が取った時だけ数える
    return visited is None or ok > visited + timedelta(minutes=30)


def plan_batch(items: list[dict], visits: dict, now: datetime, limit: int,
               hot_share: float = HOT_SHARE) -> dict:
    """今回回すスレッドと一巡日数。順番は「最後に巡回した時刻が古い順（未巡回が先）」。

    未巡回どうしは新しく登録された順（YAML の後ろ）を先にする。
    「動きのあった」スレッドには、目標日数（CYCLE_TARGET_DAYS）で一巡できる分だけ先に枠を取る
    （上限は 1 回の本数の hot_share）。残りの枠は静かなスレッドへ回す。
    """
    limit = max(0, int(limit))

    def key(it: dict):
        v = visits.get(it["stream_key"]) or {}
        return (str(v.get("last_visit_at") or ""), -int(it["order"]), it["stream_key"])

    hot, cold = [], []
    for it in items:
        (hot if is_active(it, visits.get(it["stream_key"]), now) else cold).append(it)
    hot.sort(key=key)
    cold.sort(key=key)
    runs_in_target = max(1, CYCLE_TARGET_DAYS // INTERVAL_DAYS)
    if cold:
        hot_slots = min(len(hot), int(limit * hot_share), math.ceil(len(hot) / runs_in_target))
    else:
        hot_slots = min(len(hot), limit)
    batch = hot[:hot_slots]
    batch += cold[: max(0, limit - len(batch))]
    if len(batch) < limit:  # 静かなスレッドが尽きたら残りの枠を動きのあった方へ
        batch += hot[hot_slots: hot_slots + (limit - len(batch))]
    cold_slots = max(0, min(len(cold), limit - hot_slots))

    def cycle(n: int, slots: int) -> int | None:
        if n == 0:
            return 0
        return math.ceil(n / slots) * INTERVAL_DAYS if slots > 0 else None

    hot_cycle = cycle(len(hot), hot_slots)
    cold_cycle = cycle(len(cold), cold_slots)
    cycles = [c for c in (hot_cycle, cold_cycle) if c is not None]
    worst = None if (hot_cycle is None or cold_cycle is None) else max(cycles, default=0)
    never = sum(1 for it in items if not (visits.get(it["stream_key"]) or {}).get("last_visit_at"))
    return {
        "batch": batch,
        "eligible_total": len(items),
        "active_total": len(hot),
        "quiet_total": len(cold),
        "never_visited": never,
        "per_run": limit,
        "active_slots": hot_slots,
        "quiet_slots": cold_slots,
        "interval_days": INTERVAL_DAYS,
        "cycle_days_active": hot_cycle,
        "cycle_days_quiet": cold_cycle,
        "cycle_days": worst,
        "cycle_within_target": worst is not None and worst <= CYCLE_TARGET_DAYS,
        "cycle_within_retention": worst is not None and worst < RETENTION_DAYS,
        "per_run_for_target": math.ceil(len(items) / runs_in_target) if items else 0,
    }


def batch_file_payload(batch: list[dict], now: datetime) -> dict:
    """chrline_open_chat_to_md.py --thread-mids-from が読む形（active_thread_mids.json と同じ）。"""
    routes: dict[str, dict[str, str]] = {}
    for it in batch:
        routes.setdefault(it["route_id"], {})[it["thread_mid"]] = _iso(now)
    return {"updated_at": _iso(now), "routes": routes}


def apply_results(visits: dict, batch: list[dict], per_thread: dict, now: datetime) -> dict:
    """結果を巡回の記録に反映し、件数を返す。取りに行けたもの（ok/error）だけ巡回済みにする。"""
    counts = {"ok": 0, "error": 0, "skipped": 0, "not_reached": 0, "appended": 0, "threads_with_new": 0}
    for it in batch:
        r = per_thread.get(it["stream_key"])
        v = visits.setdefault(it["stream_key"], {})
        if not isinstance(r, dict):
            counts["not_reached"] += 1
            continue
        result = r.get("result")
        n = int(r.get("appended") or 0)
        if result == "skipped":
            counts["skipped"] += 1
            continue
        v["last_visit_at"] = _iso(now)
        if result == "ok":
            counts["ok"] += 1
            v["error_streak"] = 0
        else:
            counts["error"] += 1
            v["error_streak"] = int(v.get("error_streak") or 0) + 1
        if n > 0:
            counts["appended"] += n
            counts["threads_with_new"] += 1
            v["last_new_at"] = _iso(now)
            v["found_total"] = int(v.get("found_total") or 0) + n
    return counts


def oldest_visit_days(items: list[dict], visits: dict, now: datetime) -> float | None:
    """対象のうち一番長く巡回していないスレッドの経過日数（未巡回があれば None）。"""
    ages = []
    for it in items:
        t = _parse((visits.get(it["stream_key"]) or {}).get("last_visit_at"))
        if t is None:
            return None
        ages.append((now - t).total_seconds() / 86400)
    return round(max(ages), 1) if ages else 0.0


# ---- 実行（副作用あり） ----


def load_routes(path: Path) -> list[dict]:
    import yaml  # .venv-patch / selenium_env にある

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    routes = data.get("routes") if isinstance(data, dict) else data
    return [r for r in routes or [] if isinstance(r, dict)]


def load_env(repo: Path) -> dict:
    env = os.environ.copy()
    try:
        from dotenv import dotenv_values
    except ImportError:
        return env
    for f in (repo / ".env.jarvis_private", repo / "line_unofficial_poc" / ".env"):
        if f.is_file():  # 値は表示しない
            env.update({k: v for k, v in dotenv_values(f).items() if v is not None})
    return env


def run_bounded(command: list[str], *, env: dict, cwd: Path, log: Path, timeout: int) -> int:
    """段のプロセスグループごと打ち切る（LINE のセッションロックを孤児に残さない）。"""
    with log.open("a", encoding="utf-8") as out:
        p = subprocess.Popen(command, env=env, cwd=str(cwd), stdout=out, stderr=out, text=True,
                             start_new_session=True)
        try:
            return p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            for sig, wait in ((signal.SIGTERM, 20), (signal.SIGKILL, None)):
                try:
                    os.killpg(p.pid, sig)
                except ProcessLookupError:
                    pass
                try:
                    p.wait(timeout=wait)
                    break
                except subprocess.TimeoutExpired:
                    continue
            return 124


def mac_line_running() -> bool:
    return subprocess.run(["pgrep", "-f", r"application\.jp\.naver\.line\.mac|/Applications/LINE\.app"],
                          capture_output=True).returncode == 0


def watch_alive() -> bool:
    for _ in range(20):
        if subprocess.run(["pgrep", "-f", "chrline_open_chat_realtime_watch.py"], capture_output=True).returncode == 0:
            return True
        time.sleep(0.5)
    return False


def record(health: dict, now: datetime) -> None:
    """前回の成功時刻を引き継いで health を書き、履歴に1行足す。"""
    prev = _read_json(ROTATION_HEALTH)
    health.setdefault("at", _iso(now))
    if health.get("state") == "done":
        health["last_success_at"] = health["at"]
    elif prev.get("last_success_at"):
        health["last_success_at"] = prev["last_success_at"]
    health["found_total_all_runs"] = int(prev.get("found_total_all_runs") or 0) + int(health.get("appended") or 0)
    _write_json(ROTATION_HEALTH, health)
    with ROTATION_HISTORY.open("a", encoding="utf-8") as f:
        f.write(json.dumps(health, ensure_ascii=False) + "\n")


def build_plan(repo: Path, limit: int, now: datetime) -> tuple[dict, list[dict], dict]:
    poc = repo / "line_unofficial_poc"
    routes = load_routes(poc / "open_chat_routes.yaml")
    streams = _read_json(poc / ".line_auth" / ".chrline_open_chat_state.json").get("streams") or {}
    if not streams:
        raise RuntimeError("同期位置の記録（.chrline_open_chat_state.json）を読めない")
    active = _read_json(poc / ".line_auth" / "active_thread_mids.json")
    state = _read_json(ROTATION_STATE)
    visits = state.get("visits") if isinstance(state.get("visits"), dict) else {}
    items = eligible_threads(routes, streams, active, now)
    return plan_batch(items, visits, now, limit), items, visits


def summary_line(h: dict) -> str:
    return (f"オプチャ週1巡回: {h.get('state')}"
            + (f"（{h.get('reason')}）" if h.get("reason") else "")
            + f" 回した{h.get('ok', 0) + h.get('error', 0)}本/上限{h.get('per_run')}本・"
            f"通知に出ていなかった返信{h.get('appended', 0)}件（{h.get('threads_with_new', 0)}本）・"
            f"対象{h.get('eligible_total')}本・一巡{h.get('cycle_days')}日")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo-root", type=Path, default=GIT_REPOS, help="データ（routes・同期位置・.env）がある main checkout")
    ap.add_argument("--code-root", type=Path, help="取得の道具のコード（既定は --repo-root。試しで worktree のコードを使う時だけ）")
    ap.add_argument("--max-threads", type=int, default=MAX_THREADS_PER_RUN, help="今回の本数の上限（試しは 5 以内）")
    ap.add_argument("--plan", action="store_true", help="選ぶだけ。LINE に触らず、記録も変えない")
    a = ap.parse_args(argv)
    repo = a.repo_root.resolve()
    poc = repo / "line_unofficial_poc"
    code_poc = (a.code_root or a.repo_root).resolve() / "line_unofficial_poc"
    now = datetime.now(timezone.utc)
    OPS_STATE.mkdir(parents=True, exist_ok=True, mode=0o700)

    if a.plan:
        plan, items, visits = build_plan(repo, a.max_threads, now)
        out = {k: v for k, v in plan.items() if k != "batch"}
        out["oldest_visit_days"] = oldest_visit_days(items, visits, now)
        print(json.dumps(out, ensure_ascii=False))
        return 0

    base = {"per_run": a.max_threads, "interval_days": INTERVAL_DAYS}
    with LOCK_FILE.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            record({**base, "state": "skipped", "reason": "daily_run_in_progress"}, now)
            print(json.dumps({"state": "skipped", "reason": "daily_run_in_progress"}))
            return 75
        markers = [p.name for p in relogin_markers(repo) if p.exists()]
        if markers:
            # 再ログインは松野さんの QR が要る。ここでは LINE に触らず、印を残して止まる
            h = {**base, "state": "stopped", "reason": "relogin_required", "markers": markers}
            record(h, now)
            print(summary_line(h))
            return 3
        if mac_line_running():
            record({**base, "state": "blocked", "reason": "mac_line_running"}, now)
            print(json.dumps({"state": "blocked", "reason": "mac_line_running"}))
            return 75
        try:
            plan, items, visits = build_plan(repo, a.max_threads, now)
        except Exception as e:  # 読めないのを「対象なし」と扱わない
            h = {**base, "state": "failed", "reason": "plan_unreadable:" + type(e).__name__}
            record(h, now)
            print(summary_line(h))
            return 1
        batch = plan["batch"]
        h = {**base, **{k: v for k, v in plan.items() if k != "batch"}, "batch": len(batch)}
        if not batch:
            h.update(state="done", ok=0, error=0, appended=0, threads_with_new=0)
            record(h, now)
            print(summary_line(h))
            return 0
        batch_path = OPS_STATE / "thread_rotation_batch.json"
        stats_path = OPS_STATE / "thread_rotation_stats.json"
        stats_path.unlink(missing_ok=True)
        _write_json(batch_path, batch_file_payload(batch, now))
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = LOG_DIR / f"rotation_{datetime.now(JST).strftime('%Y%m%d_%H%M%S')}.log"
        env = load_env(repo)
        started = time.monotonic()
        rc = None
        paused = False
        try:
            subprocess.run([str(poc / "launchd" / "open_chat_watch_pause.sh")], capture_output=True)
            paused = True
            rc = run_bounded(
                [str(poc / "run_patch.sh"), str(code_poc / "chrline_open_chat_to_md.py"),
                 "--routes-yaml", str(poc / "open_chat_routes.yaml"), "--threads-only",
                 "--thread-mids-from", str(batch_path), "--keep-tokens-on-401", "--no-route-health",
                 "--max-thread-pages-per-stream", str(MAX_THREAD_PAGES), "--stats-json", str(stats_path)],
                env=env, cwd=poc, log=log, timeout=STAGE_TIMEOUT_SEC)
        finally:
            if paused:
                subprocess.run([str(poc / "launchd" / "open_chat_watch_resume.sh")], capture_output=True)
                h["watch_running"] = watch_alive()
        h["elapsed_sec"] = round(time.monotonic() - started, 1)
        h["rc"] = rc
        stats = _read_json(stats_path)
        per_thread = stats.get("per_thread") if isinstance(stats.get("per_thread"), dict) else {}
        counts = apply_results(visits, batch, per_thread, now)
        h.update(counts)
        if counts["ok"] + counts["error"]:
            _write_json(ROTATION_STATE, {"updated_at": _iso(now), "visits": visits})
        h["oldest_visit_days"] = oldest_visit_days(items, visits, now)
        new_markers = [p.name for p in relogin_markers(repo) if p.exists()]
        if new_markers:
            h.update(state="stopped", reason="relogin_required", markers=new_markers)
        elif rc != 0 or not stats:
            h.update(state="failed", reason="stage_timeout" if rc == 124 else
                     ("no_stats(session_locked_or_login_failed)" if not stats else f"rc_{rc}"))
        elif counts["ok"] == 0 and counts["error"]:
            h.update(state="failed", reason="all_threads_failed")
        else:
            h["state"] = "done"
        if h.get("watch_running") is False:
            h["requires_attention"] = "watch_resume_failed"
        h["log"] = log.name
        record(h, now)
        print(summary_line(h))
        if h["state"] == "stopped":
            return 3
        return 0 if h["state"] == "done" and h.get("watch_running") else 1


if __name__ == "__main__":
    raise SystemExit(main())
