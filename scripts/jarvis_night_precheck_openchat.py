#!/usr/bin/env python3
"""夜の点検（21:10 precheck）の追加分: LINE オープンチャット取込の抜け（2026-12-08 追加）。

オプチャは過去30日しか取り直せないので、止まりを早く起こすのが目的。
`scripts/jarvis_111_night_precheck.py` から呼ばれる（呼び出し口・終了コードはそちら）。
読み取りだけ。標準ライブラリのみ。ネットワーク・DB・Slack は使わない。部屋名は出さない（件数だけ）。

判定（赤＝異常で AI を起こす、黄＝参考の行だけ。読めない時は赤）:
  N1 最後に本文の回が成功した時刻（sync_*.log の `# end md_rc=0 db_rc=0 …` と daily_health.json の at/text_rc）
     赤: 36時間以上前（7:40 と 20:30 が2回続けて失敗）／黄: 14時間以上前。期限まで残り日数を必ず出す
  N2 全部屋の md にある前日の見出し件数の合計（1メッセージ1見出し）
     赤: 0件・md が読めない／黄: 15件未満（過去30日の最少は56件）
  N4 再ログイン印・監視再開失敗印・NEEDS_RELOGIN（今の状態なので過去日の試し判定では見ない）
     赤: どれかがある、daily_health に requires_attention がある
  N5 毎日の回の結果が blocked: mac_line_running（launchd.out.log の最後の2回。時刻が無いので過去日は見ない）
     赤: 2回続く／黄: 1回
  N6（代替）画面へ送る元の openchat_thread_health.json の updated_at
     赤: 36時間以上前／黄: 14時間以上前。画面（Jarvis Supabase sync_meta）そのものは読まない
  N8 週1巡回（scripts/jarvis_openchat_thread_rotation.py・2026-12-08 追加）の thread_rotation_health.json
     赤: 前回が失敗・再ログインで停止・監視復帰失敗／前回の成功から NIGHT_RED_DAYS 日以上
     黄: 記録が無い（有効化前なら正常）・見送り・前回の成功から NIGHT_YELLOW_DAYS 日以上・一巡が30日以上
     参考: 通知に出ていなかった返信を拾った件数。閾値は巡回スクリプトの【差し替え】を読む（1か所）
  N9 md と DB と公開状態の突き合わせ（scripts/jarvis_openchat_reconcile.py・2026-12-08 追加）
     毎日の回の後に突き合わせが残す openchat_reconcile_health.json を読む（DB はここでは読まない）
     赤: 記録が無い・読めなかった（failed）・最終実行から NIGHT_RED_HOURS 時間以上
         md にあって DB に無い id／staging のまま／公開後 EMBED_GRACE_HOURS を過ぎても埋め込みが無い／md が無い部屋
     黄: 最終実行から NIGHT_YELLOW_HOURS 時間以上。閾値は突き合わせスクリプトの【差し替え】を読む（1か所）
  N3（DB 件数 ÷ md 件数）は N9 に置き換えた: precheck の中では秘密鍵の読込とネットワークを使わず、
     毎日の回（DB を読める環境）で突き合わせた件数だけを読む。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jarvis_openchat_reconcile as reconcile
import jarvis_openchat_thread_rotation as rotation

JST = timezone(timedelta(hours=9))

# ==== 【差し替え】環境ごとに変える値はここだけ ====
HOME = Path.home()
GIT_REPOS = HOME / "git-repos"  # launchd が動く main checkout
OPS_STATE = HOME / ".local" / "share" / "jarvis" / "openchat-ops"
DAILY_HEALTH = OPS_STATE / "daily_health.json"
SYNC_LOG_DIR = HOME / "Library" / "Logs" / "jarvis_openchat_sync"
LAUNCHD_OUT = SYNC_LOG_DIR / "launchd.out.log"
ROUTES_YAML = GIT_REPOS / "line_unofficial_poc" / "open_chat_routes.yaml"
THREAD_HEALTH = GIT_REPOS / ".jarvis_state" / "openchat_thread_health.json"
RELOGIN_MARKERS = (
    HOME / "Library" / "Logs" / "line_open_chat" / "watch_relogin_required.json",
    HOME / "Library" / "Logs" / "line_open_chat" / "NEEDS_RELOGIN.txt",
    GIT_REPOS / "line_unofficial_poc" / ".line_auth" / "WATCH_RESUME_FAILED.txt",
)
RETENTION_DAYS = 30
RED_HOURS = 36
YELLOW_HOURS = 14
N2_YELLOW_BELOW = 15
# ==== 差し替えここまで ====

Result = tuple[list[str], list[str]]
END_RE = re.compile(
    r"^# end md_rc=(\S+) db_rc=(\S+).*?(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ([+-]\d{4})\s*$", re.M
)
HEADING_RE = re.compile(r"^#{2,4} (\d{4})[/-](\d{2})[/-](\d{2})", re.M)


def last_text_success(sync_texts: list[str], health: dict | None, now: datetime) -> datetime | None:
    """本文の回が最後に成功した時刻（now 以前）。"""
    best: datetime | None = None
    for text in sync_texts:
        for md_rc, db_rc, ts, tz in END_RE.findall(text):
            if md_rc != "0" or db_rc != "0":
                continue
            try:
                t = datetime.strptime(f"{ts} {tz}", "%Y-%m-%d %H:%M:%S %z").astimezone(JST)
            except ValueError:
                continue
            if t <= now and (best is None or t > best):
                best = t
    if health and health.get("text_rc") == 0 and health.get("at"):
        try:
            t = datetime.fromisoformat(str(health["at"])).astimezone(JST)
            if t <= now and (best is None or t > best):
                best = t
        except ValueError:
            pass
    return best


def check_n1(last_ok: datetime | None, now: datetime) -> Result:
    if last_ok is None:
        return ["オプチャN1: 本文の回の成功記録を読めない"], []
    hours = (now - last_ok).total_seconds() / 3600
    left = RETENTION_DAYS - hours / 24
    info = f"オプチャ: 最後の本文取込から{int(hours)}時間（期限まで残り{left:.1f}日）"
    if hours >= RED_HOURS:
        return [f"オプチャN1: 本文の回が{int(hours)}時間成功していない（期限まで残り{left:.1f}日）"], []
    if hours >= YELLOW_HOURS:
        return [], [f"オプチャN1 黄: {info}"]
    return [], [info]


def md_paths_from_routes(yaml_text: str) -> list[Path]:
    """routes YAML の output_md（PyYAML 無しで読む）。"""
    out = []
    for raw in re.findall(r"^\s*output_md:\s*(.+?)\s*$", yaml_text, re.M):
        out.append(Path(raw.strip().strip("'\"")).expanduser())
    return out


def count_day_headings(texts: list[str], day: str) -> int:
    """day=YYYYMMDD の見出し件数の合計。"""
    return sum(1 for t in texts for y, m, d in HEADING_RE.findall(t) if f"{y}{m}{d}" == day)


def check_n2(texts: list[str] | None, unreadable: int, now: datetime) -> Result:
    if texts is None:
        return ["オプチャN2: 部屋の一覧（routes）を読めない"], []
    ab: list[str] = []
    if unreadable:
        ab.append(f"オプチャN2: md が{unreadable}本読めない")
    if not texts:
        return ab or ["オプチャN2: md が0本"], []
    day = (now - timedelta(days=1)).strftime("%Y%m%d")
    n = count_day_headings(texts, day)
    if n == 0:
        ab.append("オプチャN2: 前日の見出しが全部屋で0件")
        return ab, []
    if n < N2_YELLOW_BELOW:
        return ab, [f"オプチャN2 黄: 前日の見出し{n}件（{N2_YELLOW_BELOW}件未満）"]
    return ab, [f"オプチャN2: 前日の見出し{n}件"]


def check_n4(existing: list[str], health: dict | None, live: bool) -> Result:
    if not live:
        return [], ["オプチャN4: 印は今の状態だけ（過去日は見ない）"]
    ab = [f"オプチャN4: 再ログイン等の印あり（{name}）" for name in existing]
    if health and health.get("requires_attention"):
        ab.append("オプチャN4: daily_health に要対応の印あり")
    return ab, []


def run_results(launchd_text: str) -> list[str]:
    """launchd.out.log の JSON 行から毎日の回の結果を古い順に（blocked / done）。"""
    out = []
    for ln in launchd_text.splitlines():
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            v = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(v, dict):
            continue
        if v.get("state") == "blocked":
            out.append("blocked:" + str(v.get("reason", "")))
        elif "at" in v:
            out.append("done")
    return out


def check_n5(launchd_text: str | None, live: bool) -> Result:
    if not live:
        return [], ["オプチャN5: 時刻の無い記録なので過去日は見ない"]
    if launchd_text is None:
        return ["オプチャN5: 毎日の回の記録を読めない"], []
    last2 = run_results(launchd_text)[-2:]
    blocked = [r for r in last2 if r == "blocked:mac_line_running"]
    if len(last2) == 2 and len(blocked) == 2:
        return ["オプチャN5: Mac版LINE起動中で毎日の回が2回続けて中止"], []
    if last2 and last2[-1] == "blocked:mac_line_running":
        return [], ["オプチャN5 黄: 直近の毎日の回が Mac版LINE起動中で中止"]
    return [], []


def check_n6(health_json: dict | None, now: datetime) -> Result:
    if health_json is None:
        return ["オプチャN6: openchat_thread_health.json を読めない"], []
    try:
        t = datetime.fromisoformat(str(health_json["updated_at"])).astimezone(JST)
    except Exception:
        return ["オプチャN6: openchat_thread_health の時刻を読めない"], []
    hours = (now - t).total_seconds() / 3600
    if hours >= RED_HOURS:
        return [f"オプチャN6: 画面用の点検結果が{int(hours)}時間更新されていない"], []
    if hours >= YELLOW_HOURS:
        return [], [f"オプチャN6 黄: 画面用の点検結果が{int(hours)}時間前"]
    return [], []


def check_n8(health: dict | None, now: datetime, live: bool) -> Result:
    """週1巡回。件数だけ出す（部屋名・スレッド名は出さない）。"""
    if not live:
        return [], ["オプチャN8: 週1巡回は最新の1回だけなので過去日は見ない"]
    if health is None:
        return [], ["オプチャN8 黄: 週1巡回の記録が無い（有効化前なら正常）"]
    ab: list[str] = []
    info: list[str] = []
    state = str(health.get("state") or "")
    reason = str(health.get("reason") or "")
    if state in ("failed", "stopped"):
        ab.append(f"オプチャN8: 週1巡回の前回が{'再ログイン待ちで停止' if state == 'stopped' else '失敗'}（{reason}）")
    elif state in ("skipped", "blocked"):
        info.append(f"オプチャN8 黄: 週1巡回の前回は見送り（{reason}）")
    if health.get("requires_attention"):
        ab.append("オプチャN8: 週1巡回のあと常時監視が戻っていない")
    last = None
    try:
        last = datetime.fromisoformat(str(health.get("last_success_at"))).astimezone(JST)
    except Exception:
        pass
    if last is None:
        info.append("オプチャN8 黄: 週1巡回はまだ一度も成功していない")
    else:
        days = (now - last).total_seconds() / 86400
        if days >= rotation.NIGHT_RED_DAYS:
            ab.append(f"オプチャN8: 週1巡回が{int(days)}日成功していない")
        elif days >= rotation.NIGHT_YELLOW_DAYS:
            info.append(f"オプチャN8 黄: 週1巡回の前回成功から{int(days)}日")
    cycle = health.get("cycle_days")
    if "cycle_days" in health and (not isinstance(cycle, (int, float)) or cycle >= rotation.RETENTION_DAYS):
        info.append(f"オプチャN8 黄: 週1巡回の一巡が{cycle}日（{rotation.RETENTION_DAYS}日以上・優先スレッドは"
                        f"{health.get('cycle_days_active')}日）")
    if state == "done":
        info.append(f"オプチャN8: 週1巡回で通知に出ていなかった返信{int(health.get('appended') or 0)}件"
                    f"（{int(health.get('threads_with_new') or 0)}本・回した{int(health.get('ok') or 0)}本）")
    return ab, info


def check_n9(health: dict | None, now: datetime, live: bool) -> Result:
    """md → DB → 公開 → 埋め込み の突き合わせ。件数だけ出す（部屋名・id は出さない）。"""
    if not live:
        return [], ["オプチャN9: 突き合わせは最新の1回だけなので過去日は見ない"]
    if health is None:
        return ["オプチャN9: md と DB の突き合わせの記録が無い（毎日の回の後に未実行）"], []
    at = None
    try:
        at = datetime.fromisoformat(str(health.get("at"))).astimezone(JST)
    except Exception:
        pass
    if at is None:
        return ["オプチャN9: 突き合わせの時刻を読めない"], []
    ab: list[str] = []
    info: list[str] = []
    hours = (now - at).total_seconds() / 3600
    if hours >= reconcile.NIGHT_RED_HOURS:
        ab.append(f"オプチャN9: md と DB の突き合わせが{int(hours)}時間実行されていない")
    elif hours >= reconcile.NIGHT_YELLOW_HOURS:
        info.append(f"オプチャN9 黄: 突き合わせの前回が{int(hours)}時間前")
    if health.get("state") == "failed":
        ab.append(f"オプチャN9: 突き合わせで DB か md を読めなかった（{health.get('reason') or '理由不明'}）")
        return ab, info
    c = health.get("counts")
    if not isinstance(c, dict):
        ab.append("オプチャN9: 突き合わせの件数を読めない")
        return ab, info

    def n(key: str) -> int:
        try:
            return int(c.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    if n("md_routes_missing") > 0:
        ab.append(f"オプチャN9: md が無い部屋{n('md_routes_missing')}件")
    if n("missing_in_db") >= reconcile.MISSING_RED_MIN:
        ab.append(f"オプチャN9: md にあって DB に無い書き込み{n('missing_in_db')}件（取込の抜け）")
    if n("staging_all") >= reconcile.STAGING_RED_MIN:
        ab.append(f"オプチャN9: 公開されず staging のまま{n('staging_all')}件（AI ナビから見えない）")
    if n("ready_no_embedding_stale") >= reconcile.EMBED_STALE_RED_MIN:
        ab.append(f"オプチャN9: 公開後{reconcile.EMBED_GRACE_HOURS}時間を過ぎても埋め込みが無い"
                  f"{n('ready_no_embedding_stale')}件（意味検索に出ない）")
    info.append(reconcile.summary_line({k: n(k) for k in (
        "md_ids", "md_dup_blocks", "missing_in_db", "md_ready", "md_excluded", "staging_all",
        "searchable_semantic", "ready_no_embedding", "ready_no_embedding_stale")}))
    return ab, info


# ---- 読み取り（副作用なし） ----


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def _json(p: Path) -> dict | None:
    try:
        v = json.loads(_read(p))
        return v if isinstance(v, dict) else None
    except Exception:
        return None


def collect(now: datetime, live: bool = True) -> list[Result]:
    health = _json(DAILY_HEALTH)
    sync_texts = []
    try:
        for p in sorted(SYNC_LOG_DIR.glob("sync_*.log"))[-20:]:
            try:
                sync_texts.append(_read(p))
            except Exception:
                pass
    except Exception:
        pass
    # 過去日の試し判定では daily_health（最新の1回だけ）を使わない
    last_ok = last_text_success(sync_texts, health if live else None, now)

    texts: list[str] | None
    unreadable = 0
    try:
        mds = md_paths_from_routes(_read(ROUTES_YAML))
        texts = []
        for p in mds:
            try:
                texts.append(_read(p))
            except Exception:
                unreadable += 1
    except Exception:
        texts = None

    existing = [p.name for p in RELOGIN_MARKERS if p.exists()]
    try:
        launchd_text = _read(LAUNCHD_OUT)
    except Exception:
        launchd_text = None
    thread_health = _json(THREAD_HEALTH)
    n6: Result = check_n6(thread_health, now) if live else (
        [], ["オプチャN6: 最新の1回だけなので過去日は見ない"])
    return [
        check_n1(last_ok, now),
        check_n2(texts, unreadable, now),
        check_n4(existing, health, live),
        check_n5(launchd_text, live),
        n6,
        check_n8(_json(rotation.ROTATION_HEALTH) if rotation.ROTATION_HEALTH.exists() else None, now, live),
        check_n9(_json(reconcile.RECONCILE_HEALTH), now, live),
    ]
