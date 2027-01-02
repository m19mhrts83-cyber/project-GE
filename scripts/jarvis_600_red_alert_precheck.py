#!/usr/bin/env python3
"""600室 🔴即時通知の見張り（Orca 自動実行の --precheck 用・AI は使わない）。

Orca の自動実行が 30 分ごと（7:00〜22:00）に `check` を呼ぶ。
  exit 0 = 新しい🔴の事象がある（事象ファイルを書いた）→ Orca が AI（ラコ）を呼ぶ
  exit 1 = 新しい🔴は無い（または 22:00〜7:00 の保留）→ AI は呼ばれない
  exit 2 = 見張り自身が読めない・壊れた（heartbeat に失敗を残す。Orca は precheck の失敗を黙って飛ばす）
  exit 3 = 使い方の誤り（mark-notified の相手が無い等）
111 の precheck（安全側で exit 0＝AI を呼ぶ）とは逆に、壊れた時は AI を呼ばず heartbeat に残す。
夜のまとめ（21:30）が heartbeat の last_run_at / result を見て、見張りが止まっていないか確かめる。

🔴にするもの（最初は狭く）:
  1. 定例が失敗・途中終了し、自動の再試行でも直らない（失敗が6時間以上前で後に成功が無い／2回続けて失敗）
  2. 同じ工程が3回続けて失敗（run 履歴・クラウド実行・614 の incidents の連続3回）
  3. お金の記録の誤りのおそれ（保存の読み戻しの失敗・未確認、増減メモの『集計に含めない』が未確認＝exit 4）
  4. 松野さんの操作がないと進めない（ログイン切れ・追加認証）
🔴にしないもの（夜のまとめの🟡のまま）: 値が古い・連携遅れ(sync_stopped)・費目の自動直しの失敗・画面反映の失敗・
  取得スキップ（時間外・メンテ）。heartbeat の yellow_ignored に件数だけ残す。

成功の証拠にしないもの: exit 0・ファイルがあること・0バイトのログ・`# end` 行の無いログ・Slack の控え。
  - `# end` 行が無いログは『途中終了』とも『成功』とも判定しない（portfolio の週次ログは終わっても `# end` が無い）。
  - 直った（clear）と判断するのは『最新の記録が明示的に正常』の時だけ。ログは `# end exit=0` かつ本文に
    Traceback・【要手動】・サブ工程の exit!=0 が無い時だけ正常。『failed: なし』『失敗: 0』には反応しない。
  - 記録を読めなかった・壊れていた時は『事象なし』にせず、source_errors として heartbeat に残す。

知らせ済みの控え（.jarvis_state/red_alert_ledger.json・gitignored・実額は書かない）:
  キー＝社員|事象|発生日。同じ事象（直るまで）は1回だけ。直ったあとの再発は新しい発生日で新規。
  控えへの『知らせた』は `mark-notified` だけが書く（Slack の投稿 ref が必須）。投稿済みか不明な時は
  次の回に同じ事象を previously_offered=true で再度出し、AI が #ops で照合トークンを探してから投稿する
  （二重に出さない）。再提示は最大 MAX_OFFERS 回で止め、heartbeat の stuck_offers に残す。
  控えが読めない時は空扱いにせず失敗（全部が新規になって二重通知するのを防ぐ）。

出力: .jarvis_state/red_alert_events.json（AI に渡す短い事象。実額・口座名・認証コードは入れない。
  所在＝ファイル名・件数だけで、AI が元のログを1回読む）／.jarvis_state/red_alert_heartbeat.json。
読むだけ（記録・Slack・Todoist は触らない）。標準ライブラリのみ。ネットワークは gh（GitHub Actions）のみ。
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

JST = timezone(timedelta(hours=9))
HOME = Path.home()
GH_REPO = "m19mhrts83-cyber/project-GE"
SCHEMA = 1

# 22:00〜7:00 は知らせない（朝7:00 に出す）
QUIET_START_HOUR = 22
QUIET_END_HOUR = 7
GRACE = timedelta(hours=6)          # 失敗がこれ以上前で後に成功が無い＝自動の再試行でも直らない
EXPIRE_DAYS = 14                    # 見えなくなって（直った証拠も無く）この日数たった控えは閉じる
MAX_OFFERS = 8                      # 知らせた確認が取れないまま再提示する上限（30分×8＝約4時間）
BASE_STREAK = 3
# 「松野さんの操作が要るか」の分け方（2027-01-02・アイテム889・通知は判断・答え・対応だけ）:
#   要る   ＝ログイン切れ・追加認証で、自動で戻す仕組みが無い取得元。または自動で戻せるはずの取得元が猶予を過ぎても直らない
#   要らない＝自動で再ログインできる取得元（AUTO_RELOGIN_SOURCES）が、次の定例の再試行を待っている間（猶予の内）
# 要らない間は 🔴 にも #report にも出さない（heartbeat の yellow_ignored と台帳に残る）。猶予を過ぎても直らなければ 🔴。
AUTO_RELOGIN_HOLD = timedelta(hours=6)  # 朝の catch-up → 9:10 の週次まで届く長さ。assess_series の GRACE と同じ
AUTO_RELOGIN_SOURCES = frozenset({"bloomo"})  # scripts/jarvis_mf_bloomo_balance.py の auto_relogin（プロファイルに Google ログインが残っていれば人手なしで戻る）

LOGIN_RE = re.compile(
    r"ログイン|再認証|追加認証|認証|パスワード|password|login|log-in|auth|otp|2fa|captcha|credential|セッション切れ|session.?expired",
    re.I,
)
MAINT_RE = re.compile(r"メンテ|時間外|maintenance|早朝|平日 ?\d", re.I)
EXCLUDE_UNCONFIRMED_MARKER = "『集計に含めない』を確認できない"
BAD_CONCLUSIONS = {"failure", "timed_out", "startup_failure"}

ROLES = {
    "611": "AI使用量", "612": "課金ガード", "613": "財務(Zaim)", "614": "ポイント還元",
    "615": "円動向", "616": "寄せ促し", "617": "資金移動", "618": "資産記録",
}
RULE_LABELS = {1: "定例が失敗(再試行でも直らない)", 2: "同じ工程が3回続けて停止",
               3: "お金の記録の誤りのおそれ", 4: "人の操作が必要(ログイン切れ・追加認証)"}

# 定例ログの系統: (社員, ログのディレクトリ, ファイル名の接頭辞, さかのぼる日数)
LOG_JOBS = (
    ("614", "jarvis_vpoint_routine", "run_", 3),
    ("614", "jarvis_teiki", "run_", 3),
    ("614", "jarvis_etc_rebate", "fetch_", 3),
    ("614", "jarvis_card_benefit", "run_", 3),
    ("613", "jarvis_zaim", "weekly_", 10),
)
MARKER_LOG_DIRS = (("jarvis_zaim", "weekly_"), ("jarvis_portfolio", "weekly_"))
MARKER_LOOKBACK_DAYS = 7
GHA_WORKFLOWS = (("613", "zaim-finance-sync.yml"), ("615", "yen-rate-watch.yml"))
RELEVANT_STAGES = ("criteria", "fetch", "save", "stamp", "push")  # display・slack の失敗は🟡
MAX_LOG_BYTES = 2_000_000


# ---------------------------------------------------------------- データ型

@dataclass
class Event:
    employee: str
    event_id: str
    rule: int
    headline: str
    where: list[str]
    kind: str = "condition"  # condition=直るまで続く / occurrence=1回の出来事（日数で閉じる）
    hold_sec: int = 0  # >0 の間は知らせない（自動で直る待ち）。見え始めてからこの秒数たっても直らなければ知らせる


@dataclass
class Detection:
    events: list[Event] = field(default_factory=list)
    clears: set[str] = field(default_factory=set)          # 直った証拠がある event_id
    auth_prefixes: set[str] = field(default_factory=set)   # 現在の状態を丸ごと読めた接頭辞（無い事象は直った）
    errors: list[str] = field(default_factory=list)        # 読めなかった・壊れていた
    checked: list[str] = field(default_factory=list)       # 読めた元
    yellow_ignored: dict[str, int] = field(default_factory=dict)

    def merge(self, other: "Detection") -> None:
        self.events += other.events
        self.clears |= other.clears
        self.auth_prefixes |= other.auth_prefixes
        self.errors += other.errors
        self.checked += other.checked
        for k, v in other.yellow_ignored.items():
            self.yellow_ignored[k] = self.yellow_ignored.get(k, 0) + v


@dataclass
class Ctx:
    state_dir: Path
    log_root: Path
    now: datetime
    gh_runner: Callable[[str], list[dict] | None]

    @property
    def ledger_path(self) -> Path:
        return self.state_dir / "red_alert_ledger.json"

    @property
    def events_path(self) -> Path:
        return self.state_dir / "red_alert_events.json"

    @property
    def heartbeat_path(self) -> Path:
        return self.state_dir / "red_alert_heartbeat.json"

    @property
    def emergency_path(self) -> Path:
        return self.log_root / "jarvis_600_red_alert" / "emergency.log"


class LedgerError(RuntimeError):
    pass


# ---------------------------------------------------------------- 小道具

def iso(dt: datetime) -> str:
    return dt.astimezone(JST).isoformat(timespec="seconds")


def parse_iso(s: Any) -> datetime | None:
    if not isinstance(s, str) or not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=JST)
    return dt.astimezone(JST)


def in_quiet_hours(now: datetime) -> bool:
    h = now.astimezone(JST).hour
    return h >= QUIET_START_HOUR or h < QUIET_END_HOUR


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_text_capped(path: Path) -> str:
    with path.open("rb") as f:
        data = f.read(MAX_LOG_BYTES)
    return data.decode("utf-8", errors="replace")


def log_time(name: str) -> datetime | None:
    m = re.search(r"_(\d{8})_(\d{6})\.log$", name)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=JST)
    except ValueError:
        return None


def event_key(employee: str, event_id: str, day: str) -> str:
    return f"{employee}|{event_id}|{day}"


def dedupe_token(key: str) -> str:
    return "R-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]


# ---------------------------------------------------------------- 連続失敗の判定（共通）

def assess_series(items: list[tuple[datetime, str, str]], now: datetime, *, employee: str, base_id: str,
                  what: str) -> Detection:
    """items: 新しい順 [(時刻, 'bad'|'good'|'login'|'neutral', 所在)]。

    最新の『判定できる記録』が good なら直った。bad が3回続けば規則2、2回続く／6時間以上前で後に成功が無ければ規則1。
    login は規則4（連続回数には数えない）。neutral（スキップ・end 行なし・判定不能）は無いものとして飛ばす。
    """
    d = Detection()
    id_failed, id_streak, id_login = f"{base_id}:failed", f"{base_id}:streak3", f"{base_id}:login"
    eff = [i for i in items if i[1] != "neutral"]
    if not eff:
        return d
    latest_t, latest_kind, latest_where = eff[0]
    if latest_kind == "good":
        d.clears |= {id_failed, id_streak, id_login}
        return d
    if latest_kind == "login":
        d.events.append(Event(employee, id_login, 4, f"{what}: ログイン切れ・追加認証が必要です(人の操作が必要)",
                              [latest_where]))
        return d
    streak = 0
    for _t, kind, _w in eff:
        if kind == "bad":
            streak += 1
        elif kind == "good":
            break
    wheres = [w for _t, k, w in eff[:3] if k == "bad"]
    if streak >= BASE_STREAK:
        d.events.append(Event(employee, id_streak, 2, f"{what}: 同じ定例が{streak}回続けて失敗しています", wheres))
    elif streak >= 2 or (now - latest_t) >= GRACE:
        d.events.append(Event(employee, id_failed, 1, f"{what}: 定例が失敗し、再試行でも直っていません", wheres))
    return d


# ---------------------------------------------------------------- 1. GitHub Actions

def classify_gha_run(r: dict) -> str:
    c = r.get("conclusion")
    if c == "success":
        return "good"
    if c in BAD_CONCLUSIONS:
        return "bad"
    return "neutral"  # 実行中・cancelled（補欠 cron の重なり）・skipped は判定に使わない


def detect_gha(ctx: Ctx) -> Detection:
    out = Detection()
    for employee, wf in GHA_WORKFLOWS:
        runs = ctx.gh_runner(wf)
        if runs is None:
            out.errors.append(f"gh: {wf} を読めない")
            continue
        out.checked.append(f"gh:{wf}")
        items: list[tuple[datetime, str, str]] = []
        for r in runs:
            t = parse_iso(r.get("createdAt"))
            if t is None:
                out.errors.append(f"gh: {wf} の時刻を読めない")
                continue
            items.append((t, classify_gha_run(r), f"gh run view {r.get('databaseId', '?')} -R {GH_REPO} ({wf})"))
        items.sort(key=lambda x: x[0], reverse=True)
        out.merge(assess_series(items, ctx.now, employee=employee, base_id=f"gha:{wf}",
                                what=f"クラウド実行 {wf}"))
    return out


# ---------------------------------------------------------------- 2. 定例ログ

_END_RE = re.compile(r"^# end(?P<rest>.*)$", re.M)
_DIRTY_RE = re.compile(r"Traceback \(most recent call last\)|【要手動】|^# step:\S+: exit=[1-9]", re.M)


def classify_log(text: str) -> str:
    """`# end` 行が最後にある時だけ判定する。無い・変わった形式は neutral（成功とも失敗とも言わない）。"""
    ends = list(_END_RE.finditer(text))
    if not ends:
        return "neutral"
    rest = ends[-1].group("rest").strip()
    m = re.match(r"exit=(\d+)\b", rest)
    if m:
        if int(m.group(1)) != 0:
            return "bad"
        return "neutral" if _DIRTY_RE.search(text) else "good"
    if re.match(r"ok\b", rest):
        return "neutral" if _DIRTY_RE.search(text) else "good"
    return "neutral"


def list_logs(ctx: Ctx, subdir: str, prefix: str, lookback_days: int) -> list[tuple[datetime, Path]]:
    d = ctx.log_root / subdir
    if not d.is_dir():
        return []
    found = []
    since = ctx.now - timedelta(days=lookback_days)
    for p in d.glob(f"{prefix}*.log"):
        t = log_time(p.name)
        if t is not None and since <= t <= ctx.now + timedelta(minutes=5):
            found.append((t, p))
    found.sort(key=lambda x: x[0], reverse=True)
    return found


def detect_log_jobs(ctx: Ctx) -> Detection:
    out = Detection()
    for employee, subdir, prefix, days in LOG_JOBS:
        d = ctx.log_root / subdir
        if not d.is_dir():
            out.errors.append(f"log: {subdir} が無い")
            continue
        items = []
        for t, p in list_logs(ctx, subdir, prefix, days)[:10]:
            try:
                kind = classify_log(read_text_capped(p))
            except OSError:
                out.errors.append(f"log: {subdir}/{p.name} を読めない")
                continue
            items.append((t, kind, f"log: {subdir}/{p.name}"))
        out.checked.append(f"log:{subdir}")
        out.merge(assess_series(items, ctx.now, employee=employee, base_id=f"log:{subdir}",
                                what=f"{ROLES[employee]}の定例({subdir})"))
    return out


def detect_exclude_unconfirmed(ctx: Ctx) -> Detection:
    """exit 4（Zaim に登録済みだが『集計に含めない』が未確認）の【要手動】行。1回の出来事として扱う。"""
    out = Detection()
    for subdir, prefix in MARKER_LOG_DIRS:
        if not (ctx.log_root / subdir).is_dir():
            out.errors.append(f"log: {subdir} が無い")
            continue
        out.checked.append(f"marker:{subdir}")
        for _t, p in list_logs(ctx, subdir, prefix, MARKER_LOOKBACK_DAYS):
            try:
                text = read_text_capped(p)
            except OSError:
                out.errors.append(f"log: {subdir}/{p.name} を読めない")
                continue
            if EXCLUDE_UNCONFIRMED_MARKER in text:
                out.events.append(Event(
                    "613", f"613:exclude_unconfirmed:{p.stem}", 3,
                    "Zaim に登録済みですが『集計に含めない』が確認できていません(登録し直さない・exit 4)",
                    [f"log: {subdir}/{p.name}（【要手動】の行）"], kind="occurrence"))
    return out


# ---------------------------------------------------------------- 3. 614 の run 履歴・incidents

def _read_jsonl_tail(path: Path, n: int) -> tuple[list[dict], bool]:
    """(行, 最後の行が壊れていたか)。途中の壊れた行は飛ばす。"""
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()][-n:]
    rows, last_broken = [], False
    for i, ln in enumerate(lines):
        try:
            v = json.loads(ln)
            if isinstance(v, dict):
                rows.append(v)
        except ValueError:
            if i == len(lines) - 1:
                last_broken = True
    return rows, last_broken


def detect_614_runs(ctx: Ctx) -> Detection:
    out = Detection()
    path = ctx.state_dir / "614_watch" / "runs.jsonl"
    if not path.exists():
        out.errors.append("614: runs.jsonl が無い")
        return out
    try:
        rows, last_broken = _read_jsonl_tail(path, 300)
    except OSError:
        out.errors.append("614: runs.jsonl を読めない")
        return out
    if last_broken:
        out.errors.append("614: runs.jsonl の最後の行が壊れている")
    out.checked.append("614:runs.jsonl")
    per_system: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("dry_run"):
            continue  # dry-run は成功にも失敗にも数えない
        for sysname, obj in (r.get("systems") or {}).items():
            if isinstance(obj, dict):
                t = parse_iso(obj.get("ended_at") or r.get("ended_at") or r.get("started_at"))
                if t is not None:
                    per_system.setdefault(sysname, []).append({"t": t, "obj": obj, "run_id": r.get("run_id", "?")})
    ignored_display = 0
    for sysname, lst in per_system.items():
        lst.sort(key=lambda x: x["t"], reverse=True)
        series, verify = [], []
        for e in lst:
            stages = e["obj"].get("stages") or {}
            where = f"614_watch/runs.jsonl run_id={e['run_id']} 系統={sysname}"
            relevant = [stages.get(s) or {} for s in RELEVANT_STAGES]
            text = " ".join(f"{x.get('error_code') or ''} {x.get('detail') or ''}" for x in relevant
                            if x.get("status") in ("failed", "waiting"))
            if any(x.get("status") == "failed" for x in relevant) or e["obj"].get("outcome") == "failed":
                kind = "login" if LOGIN_RE.search(text) and not MAINT_RE.search(text) else "bad"
            elif any(x.get("status") == "waiting" for x in relevant) and LOGIN_RE.search(text):
                kind = "login"
            elif e["obj"].get("outcome") == "success":
                kind = "good"
            else:
                kind = "neutral"
            series.append((e["t"], kind, where))
            sv = (stages.get("save_verify") or {}).get("status")
            if sv in ("failed", "unverified", "partial"):
                verify.append((e["t"], "bad", where))
            elif sv == "success":
                verify.append((e["t"], "good", where))
            if (stages.get("display") or {}).get("status") == "failed":
                ignored_display += 1
        out.merge(assess_series(series, ctx.now, employee="614", base_id=f"614:{sysname}",
                                what=f"ポイント還元({sysname})"))
        if verify and verify[0][1] == "bad":
            out.events.append(Event("614", f"614:{sysname}:save_verify", 3,
                                    f"ポイント還元({sysname}): 保存の読み戻しが失敗・未確認です(記録の誤りのおそれ)",
                                    [verify[0][2]]))
        elif verify:
            out.clears.add(f"614:{sysname}:save_verify")
    if ignored_display:
        out.yellow_ignored["614_display_failed_runs"] = ignored_display
    return out


def detect_614_incidents(ctx: Ctx) -> Detection:
    """614 の incidents.jsonl で『同じ障害の連続回数』が 3 以上のもの（reset／再開承認で 0 に戻る）。"""
    out = Detection()
    path = ctx.state_dir / "614_watch" / "incidents.jsonl"
    out.auth_prefixes.add("614:incident:")
    if not path.exists():
        out.checked.append("614:incidents(なし)")
        return out
    try:
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        out.errors.append("614: incidents.jsonl を読めない")
        out.auth_prefixes.clear()
        return out
    counts: dict[str, int] = {}
    broken = 0
    for ln in lines:
        try:
            ev = json.loads(ln)
        except ValueError:
            broken += 1
            continue
        if not isinstance(ev, dict) or not ev.get("key"):
            continue
        k = str(ev["key"])
        if ev.get("event") == "occurred":
            counts[k] = counts.get(k, 0) + 1
        elif ev.get("event") in ("reset", "resume_approved"):
            counts[k] = 0
    if broken:
        out.errors.append(f"614: incidents.jsonl の壊れた行 {broken} 件")
        out.auth_prefixes.clear()  # 数え間違いの可能性。直った扱いにしない
    out.checked.append("614:incidents.jsonl")
    for k, n in counts.items():
        if n >= BASE_STREAK:
            out.events.append(Event("614", f"614:incident:{k}", 2, f"ポイント還元: 同じ障害が{n}回続けて起きています",
                                    ["614_watch/incidents.jsonl"]))
    return out


# ---------------------------------------------------------------- 4. 618 の run 記録と取得元

def detect_618_runs(ctx: Ctx) -> Detection:
    out = Detection()
    d = ctx.log_root / "jarvis_portfolio" / "asset618-runs"
    if not d.is_dir():
        out.errors.append("618: asset618-runs が無い")
        return out
    files = sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:8]
    runs = []
    for p in files:
        try:
            r = read_json(p)
        except (OSError, ValueError):
            out.errors.append(f"618: {p.name} を読めない")
            continue
        t = parse_iso(r.get("started_at"))
        if isinstance(r, dict) and t is not None:
            runs.append((t, r, p.name))
    out.checked.append("618:asset618-runs")
    runs.sort(key=lambda x: x[0], reverse=True)
    series, readback = [], []
    for t, r, name in runs:
        status = r.get("status")
        where = f"asset618-runs/{name}"
        if status == "failed" or (status == "running" and ctx.now - t >= timedelta(hours=3)):
            series.append((t, "bad", where))  # running のまま3時間＝途中終了
        elif status in ("complete", "partial"):
            series.append((t, "good", where))
        else:
            series.append((t, "neutral", where))
        rb = r.get("numeric_readbacks")
        if isinstance(rb, dict) and status != "running":
            bad = sum(1 for grp in rb.values() if isinstance(grp, dict)
                      for v in grp.values()
                      if not (isinstance(v, dict) and v.get("status") in ("verified", "not_collected")))
            readback.append((t, "bad" if bad else "good", where, bad))
    out.merge(assess_series(series, ctx.now, employee="618", base_id="618:run", what="資産記録の週次"))
    if readback and readback[0][1] == "bad":
        out.events.append(Event("618", "618:readback", 3,
                                f"資産記録: 数値の保存の読み戻しが未完・不一致の行が {readback[0][3]} 件あります",
                                [readback[0][2]]))
    elif readback:
        out.clears.add("618:readback")
    return out


def detect_618_sources(ctx: Ctx) -> Detection:
    out = Detection()
    path = ctx.state_dir / "portfolio_weekly.json"
    if not path.exists():
        out.errors.append("618: portfolio_weekly.json が無い")
        return out
    try:
        data = read_json(path)
        sources = data["sources"]
        if not isinstance(sources, dict):
            raise ValueError
    except (OSError, ValueError, KeyError):
        out.errors.append("618: portfolio_weekly.json を読めない")
        return out
    out.checked.append("618:portfolio_weekly.json")
    out.auth_prefixes.add("618:login:")
    ignored = 0
    for sid, row in sources.items():
        if not isinstance(row, dict) or row.get("status") not in ("skipped", "error"):
            continue
        text = f"{row.get('reason') or ''} {row.get('note') or ''}"
        if LOGIN_RE.search(text) and not MAINT_RE.search(text):
            # 操作が要るか: 自動で再ログインできる取得元は、次の定例の再試行を待つ間は知らせない（猶予は AUTO_RELOGIN_HOLD）。
            # 猶予を過ぎても直らなければ、人の操作が要る 🔴 として出す。自動で戻せない取得元（OTP など）はすぐ出す。
            auto = sid in AUTO_RELOGIN_SOURCES
            out.events.append(Event("618", f"618:login:{sid}", 4,
                                    f"資産記録({sid}): ログイン切れ・追加認証が必要です(人の操作が必要)",
                                    ["state: portfolio_weekly.json の sources に理由あり"],
                                    hold_sec=int(AUTO_RELOGIN_HOLD.total_seconds()) if auto else 0))
        else:
            ignored += 1
    if ignored:
        out.yellow_ignored["618_sources_skipped_or_error"] = ignored
    return out


# ---------------------------------------------------------------- 5. 613 の状態ファイル

def detect_613_state(ctx: Ctx) -> Detection:
    out = Detection()
    # 5a. 連携の再認証待ち（sync_stopped=連携遅れは🟡）
    p = ctx.state_dir / "zaim_bank_sync.json"
    try:
        data = read_json(p)
        n_reauth = n_stopped = 0
        for key in ("stale", "missing", "ok", "alive_no_txn", "unlinkable"):
            for x in data.get(key) or []:
                st = x.get("sync_state") if isinstance(x, dict) else None
                n_reauth += st == "needs_reauth"
                n_stopped += st == "sync_stopped"
        out.checked.append("613:zaim_bank_sync.json")
        out.auth_prefixes.add("613:bank_reauth")
        if n_reauth:
            out.events.append(Event("613", "613:bank_reauth", 4,
                                    f"財務: 銀行連携の再認証が必要なものが {n_reauth} 件あります(人の操作が必要)",
                                    ["state: zaim_bank_sync.json(sync_state=needs_reauth)"]))
        if n_stopped:
            out.yellow_ignored["613_sync_stopped"] = n_stopped
    except (OSError, ValueError, AttributeError):
        out.errors.append("613: zaim_bank_sync.json を読めない")
    # 5b. 自動ログインの試行（ログイン・認証系の理由だけ）
    p = ctx.state_dir / "zaim_bank_auto.json"
    try:
        data = read_json(p)
        attempts = data["attempts"]
        n = sum(1 for a in attempts.values() if isinstance(a, dict) and a.get("ok") is False
                and LOGIN_RE.search(str(a.get("reason") or "")) and not MAINT_RE.search(str(a.get("reason") or "")))
        out.checked.append("613:zaim_bank_auto.json")
        out.auth_prefixes.add("613:bank_auto_login")
        if n:
            out.events.append(Event("613", "613:bank_auto_login", 4,
                                    f"財務: 銀行の自動ログインがログイン・認証で止まっているものが {n} 件あります",
                                    ["state: zaim_bank_auto.json(attempts の理由)"]))
    except (OSError, ValueError, KeyError, AttributeError):
        out.errors.append("613: zaim_bank_auto.json を読めない")
    # 5c. 週次 CSV
    p = ctx.state_dir / "zaim_csv_weekly.json"
    try:
        data = read_json(p)
        out.checked.append("613:zaim_csv_weekly.json")
        out.auth_prefixes.add("613:csv_weekly")
        if data.get("last_ok") is False:
            kind = str(data.get("last_error_kind") or "")
            t = parse_iso(data.get("last_error_at"))
            if LOGIN_RE.search(kind):
                out.events.append(Event("613", "613:csv_weekly:login", 4,
                                        "財務: 週次 CSV の取得がログイン・認証で止まっています(人の操作が必要)",
                                        ["state: zaim_csv_weekly.json"]))
            elif t is not None and ctx.now - t >= GRACE:
                out.events.append(Event("613", "613:csv_weekly:failed", 1,
                                        "財務: 週次 CSV の取得が失敗し、再試行でも直っていません",
                                        ["state: zaim_csv_weekly.json"]))
    except (OSError, ValueError, AttributeError):
        out.errors.append("613: zaim_csv_weekly.json を読めない")
    # 費目の自動直しの失敗は🟡（件数だけ残す）
    try:
        data = read_json(ctx.state_dir / "zaim_money_apply_last.json")
        n = int(data.get("fail_n") or 0)
        if n:
            out.yellow_ignored["613_category_autofix_failed"] = n
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return out


DETECTORS: tuple[tuple[str, Callable[[Ctx], Detection]], ...] = (
    ("gha", detect_gha),
    ("log_jobs", detect_log_jobs),
    ("exclude_unconfirmed", detect_exclude_unconfirmed),
    ("614_runs", detect_614_runs),
    ("614_incidents", detect_614_incidents),
    ("618_runs", detect_618_runs),
    ("618_sources", detect_618_sources),
    ("613_state", detect_613_state),
)


def run_detectors(ctx: Ctx) -> Detection:
    total = Detection()
    for name, fn in DETECTORS:
        try:
            total.merge(fn(ctx))
        except Exception as e:  # 1つの元の失敗で全体を止めない。ただし黙らず残す
            total.errors.append(f"{name}: 例外 {type(e).__name__}")
    return total


# ---------------------------------------------------------------- 知らせ済みの控え

def empty_ledger() -> dict:
    return {"schema": SCHEMA, "episodes": {}, "updated_at": None}


def load_ledger(ctx: Ctx) -> dict:
    """無い時だけ空。あっても読めない・形が違う時は失敗（空扱いにすると全部が新規になり二重通知する）。"""
    p = ctx.ledger_path
    if not p.exists():
        return empty_ledger()
    try:
        data = read_json(p)
    except (OSError, ValueError) as e:
        raise LedgerError(f"控えを読めない({type(e).__name__})") from None
    if not isinstance(data, dict) or not isinstance(data.get("episodes"), dict):
        raise LedgerError("控えの形が違う")
    return data


def save_ledger(ctx: Ctx, ledger: dict) -> None:
    ledger["updated_at"] = iso(ctx.now)
    atomic_write_json(ctx.ledger_path, ledger)


def open_episode_for(ledger: dict, employee: str, event_id: str) -> tuple[str, dict] | None:
    for k, ep in ledger["episodes"].items():
        if ep.get("employee") == employee and ep.get("event_id") == event_id and ep.get("state") == "open":
            return k, ep
    return None


def resolve(ep: dict, now: datetime, reason: str) -> None:
    ep["state"] = "resolved"
    ep["resolved_at"] = iso(now)
    ep["resolved_reason"] = reason


def apply_detection(ledger: dict, det: Detection, now: datetime) -> list[str]:
    """検出を控えに反映し、いま有効な（開いていて今回も見えている）控えのキーを返す。"""
    active_keys: list[str] = []
    active_ids = set()
    for ev in det.events:
        active_ids.add((ev.employee, ev.event_id))
        found = open_episode_for(ledger, ev.employee, ev.event_id)
        if found:
            key, ep = found
            ep["last_seen"] = iso(now)
            ep["headline"], ep["rule"], ep["where"] = ev.headline, ev.rule, ev.where
            ep["hold_sec"] = ev.hold_sec
        else:
            day = now.astimezone(JST).strftime("%Y-%m-%d")
            key = event_key(ev.employee, ev.event_id, day)
            if key in ledger["episodes"]:  # 同じ日に直って再発: 枝番で新規にする
                n = 2
                while f"{key}#{n}" in ledger["episodes"]:
                    n += 1
                key = f"{key}#{n}"
            ledger["episodes"][key] = {
                "employee": ev.employee, "event_id": ev.event_id, "rule": ev.rule, "kind": ev.kind,
                "headline": ev.headline, "where": ev.where, "day": day, "state": "open",
                "first_seen": iso(now), "last_seen": iso(now), "offered_count": 0, "last_offered_at": None,
                "notified_at": None, "post_ref": None, "hold_sec": ev.hold_sec,
            }
        active_keys.append(key)
    for key, ep in ledger["episodes"].items():
        if ep.get("state") != "open" or (ep.get("employee"), ep.get("event_id")) in active_ids:
            continue
        eid = ep.get("event_id", "")
        if eid in det.clears:
            resolve(ep, now, "recovered")
        elif ep.get("kind") == "condition" and any(eid.startswith(p) for p in det.auth_prefixes):
            resolve(ep, now, "recovered")
        else:
            seen = parse_iso(ep.get("last_seen"))
            if seen is None or now - seen >= timedelta(days=EXPIRE_DAYS):
                resolve(ep, now, "expired")
    return active_keys


def is_held(ep: dict, now: datetime | None) -> bool:
    """自動で直る待ちの猶予の内か（見え始めから hold_sec たつまで）。now が無い時は待たせない。"""
    hold = int(ep.get("hold_sec") or 0)
    first = parse_iso(ep.get("first_seen"))
    if not hold or now is None or first is None:
        return False
    return now - first < timedelta(seconds=hold)


def pending_emissions(ledger: dict, active_keys: list[str], now: datetime | None = None) -> list[str]:
    out = []
    for key in active_keys:
        ep = ledger["episodes"][key]
        if is_held(ep, now):
            continue
        if ep.get("notified_at") is None and int(ep.get("offered_count") or 0) < MAX_OFFERS:
            out.append(key)
    return out


def stuck_offers(ledger: dict, active_keys: list[str]) -> list[str]:
    return [k for k in active_keys if ledger["episodes"][k].get("notified_at") is None
            and int(ledger["episodes"][k].get("offered_count") or 0) >= MAX_OFFERS]


# ---------------------------------------------------------------- 出力

def build_events_file(ctx: Ctx, ledger: dict, keys: list[str]) -> dict:
    batch = ctx.now.astimezone(JST).strftime("%Y%m%dT%H%M%S")
    events = []
    for key in keys:
        ep = ledger["episodes"][key]
        events.append({
            "key": key,
            "employee": ep["employee"], "role": ROLES.get(ep["employee"], ""),
            "rule": ep["rule"], "rule_label": RULE_LABELS.get(ep["rule"], ""),
            "headline": ep["headline"], "where": ep["where"],
            "first_seen": ep["first_seen"],
            "previously_offered": int(ep.get("offered_count") or 0) > 0,
            "dedupe_token": dedupe_token(key),
        })
    return {
        "schema": SCHEMA, "batch_id": batch, "generated_at": iso(ctx.now), "channel": "#ops",
        "events": events,
        "how_to": [
            "where の元(ログ・状態ファイル)を1回だけ読み、事実を短く確かめてから #ops に1通出す。実額は必要な分だけ・口座番号と認証コードは書かない",
            "previously_offered=true の事象は、投稿前に #ops で dedupe_token を検索し、既にあれば再投稿せず mark-notified だけ行う",
            "投稿文に dedupe_token を入れる。投稿が届いたと確かめられた後だけ: "
            "python3 scripts/jarvis_600_red_alert_precheck.py mark-notified --key <key> --post-ref <Slack の投稿 ref>",
            "確かめられない時は mark-notified しない（次の回に同じ事象が出る。二重投稿は照合トークンで防ぐ）",
        ],
    }


def make_heartbeat(ctx: Ctx, *, result: str, exit_code: int, det: Detection | None, emitted: int,
                   open_unnotified: int, stuck: list[str], error: str | None, prev: dict | None) -> dict:
    labels = {
        "ok_events": "判定: 新しい🔴あり(AIを呼ぶ)", "ok_none": "判定: 正常(新しい🔴なし)",
        "partial": "判定: 一部の元を読めなかった(新しい🔴なし)", "hold_night": "判定: 夜間保留(朝7時に出す)",
        "failed": "判定: 見張り失敗(読めない・壊れた)",
    }
    hb = {
        "schema": SCHEMA, "last_run_at": iso(ctx.now), "result": result, "exit_code": exit_code,
        "verdict": labels.get(result, result),
        "emitted_count": emitted, "open_unnotified": open_unnotified, "stuck_offers": stuck,
        "source_errors": (det.errors if det else []), "sources_checked": (det.checked if det else []),
        "yellow_ignored": (det.yellow_ignored if det else {}), "error": error,
    }
    ok_like = result in ("ok_events", "ok_none", "hold_night")
    hb["last_ok_at"] = iso(ctx.now) if ok_like else (prev or {}).get("last_ok_at")
    hb["last_events_at"] = iso(ctx.now) if result == "ok_events" else (prev or {}).get("last_events_at")
    hb["last_failed_at"] = iso(ctx.now) if result == "failed" else (prev or {}).get("last_failed_at")
    return hb


def emergency(ctx: Ctx, msg: str) -> None:
    """heartbeat も書けない時の最後の砦（別の場所に1行）。"""
    with contextlib.suppress(Exception):
        ctx.emergency_path.parent.mkdir(parents=True, exist_ok=True)
        with ctx.emergency_path.open("a", encoding="utf-8") as f:
            f.write(f"{iso(ctx.now)} {msg}\n")


def read_prev_heartbeat(ctx: Ctx) -> dict | None:
    with contextlib.suppress(Exception):
        v = read_json(ctx.heartbeat_path)
        return v if isinstance(v, dict) else None
    return None


def write_heartbeat(ctx: Ctx, hb: dict) -> bool:
    try:
        atomic_write_json(ctx.heartbeat_path, hb)
        return True
    except Exception as e:
        emergency(ctx, f"heartbeat を書けない: {type(e).__name__} result={hb.get('result')}")
        print(f"heartbeat を書けない({type(e).__name__})", file=sys.stderr)
        return False


@contextlib.contextmanager
def ledger_lock(ctx: Ctx, timeout: float = 15.0):
    ctx.state_dir.mkdir(parents=True, exist_ok=True)
    f = open(ctx.state_dir / "red_alert_ledger.lock", "a+")
    try:
        end = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise LedgerError("控えのロックを取れない") from None
                time.sleep(0.2)
        yield
    finally:
        with contextlib.suppress(Exception):
            fcntl.flock(f, fcntl.LOCK_UN)
        f.close()


# ---------------------------------------------------------------- サブコマンド

def cmd_check(ctx: Ctx, *, dry_run: bool = False) -> int:
    prev = read_prev_heartbeat(ctx)
    det: Detection | None = None
    try:
        det = run_detectors(ctx)
        with (contextlib.nullcontext() if dry_run else ledger_lock(ctx)):  # dry-run は何も作らない
            ledger = load_ledger(ctx)
            active = apply_detection(ledger, det, ctx.now)
            quiet = in_quiet_hours(ctx.now)
            emit = [] if quiet else pending_emissions(ledger, active, ctx.now)
            stuck = [] if quiet else stuck_offers(ledger, active)
            held = [k for k in active if is_held(ledger["episodes"][k], ctx.now)]
            if held:  # 自動で直る待ち: 知らせない。件数だけ heartbeat に残す
                det.yellow_ignored["auto_recovery_wait"] = len(held)
            open_unnotified = sum(1 for k in active if ledger["episodes"][k].get("notified_at") is None
                                  and k not in held)
            if dry_run:
                print(json.dumps({"dry_run": True, "would_emit": emit, "quiet": quiet, "source_errors": det.errors,
                                  "yellow_ignored": det.yellow_ignored}, ensure_ascii=False))
                return 0 if emit else 1
            if emit:
                payload = build_events_file(ctx, ledger, emit)  # previously_offered は加算の前の回数で決める
                for k in emit:
                    ep = ledger["episodes"][k]
                    ep["offered_count"] = int(ep.get("offered_count") or 0) + 1
                    ep["last_offered_at"] = iso(ctx.now)
                atomic_write_json(ctx.events_path, payload)
            # 事象が無い回は事象ファイルに触れない（AI が読んでいる最中に空へ書き換えない）。
            # AI は exit 0 の直後にだけ呼ばれ、generated_at と batch_id で新しさを確かめる。
            save_ledger(ctx, ledger)
        result = "ok_events" if emit else ("hold_night" if quiet and open_unnotified else
                                            ("partial" if det.errors else "ok_none"))
        code = 0 if emit else 1
        hb = make_heartbeat(ctx, result=result, exit_code=code, det=det, emitted=len(emit),
                            open_unnotified=open_unnotified, stuck=stuck, error=None, prev=prev)
        if not write_heartbeat(ctx, hb):
            return 2  # 見張りが動いた証拠を残せない時は、AI を呼ばず失敗にする
        print(f"🔴あり {len(emit)}件(AIを呼ぶ)" if emit else
              ("夜間保留(朝7時に出す)" if result == "hold_night" else "新しい🔴なし(AIは呼ばない)")
              + (f" 読めない元 {len(det.errors)}件" if det.errors else ""))
        return code
    except Exception as e:
        msg = f"{type(e).__name__}: {e}" if isinstance(e, LedgerError) else type(e).__name__
        emergency(ctx, f"check 失敗: {msg}")
        hb = make_heartbeat(ctx, result="failed", exit_code=2, det=det, emitted=0, open_unnotified=0, stuck=[],
                            error=msg, prev=prev)
        write_heartbeat(ctx, hb)
        print(f"見張り失敗: {msg}", file=sys.stderr)
        if os.environ.get("JARVIS_RED_ALERT_DEBUG"):
            traceback.print_exc()
        return 2


def valid_post_ref(ref: str) -> bool:
    ref = (ref or "").strip()
    return len(ref) >= 8 and not re.search(r"\s", ref) and ref.lower() not in {"unknown", "none", "pending", "failed"}


def cmd_mark_notified(ctx: Ctx, keys: list[str], post_ref: str) -> int:
    """投稿が届いたと確かめられた後だけ呼ぶ。Slack の投稿 ref が無いものは受け付けない。"""
    if not keys:
        print("--key が必要", file=sys.stderr)
        return 3
    if not valid_post_ref(post_ref):
        print("--post-ref（Slack の投稿 ref・空白なし8字以上）が必要。確かめられない時は控えない", file=sys.stderr)
        return 3
    try:
        with ledger_lock(ctx):
            ledger = load_ledger(ctx)
            missing = [k for k in keys if k not in ledger["episodes"]]
            if missing:
                print(f"控えに無いキー {len(missing)}件。何も書かない", file=sys.stderr)
                return 3
            for k in keys:
                ep = ledger["episodes"][k]
                if ep.get("notified_at") is None:
                    ep["notified_at"] = iso(ctx.now)
                    ep["post_ref"] = post_ref.strip()[:200]
            save_ledger(ctx, ledger)
    except Exception as e:
        emergency(ctx, f"mark-notified 失敗: {type(e).__name__}")
        print(f"控えを書けない({type(e).__name__})", file=sys.stderr)
        return 2
    print(f"知らせ済みにした {len(keys)}件")
    return 0


def cmd_baseline(ctx: Ctx) -> int:
    """導入時に1回: いま既にある事象を『知らせ済み(baseline)』にして、初回の連続通知を防ぐ。"""
    try:
        det = run_detectors(ctx)
        with ledger_lock(ctx):
            ledger = load_ledger(ctx)
            active = apply_detection(ledger, det, ctx.now)
            n = 0
            for k in active:
                ep = ledger["episodes"][k]
                if ep.get("notified_at") is None:
                    ep["notified_at"] = iso(ctx.now)
                    ep["post_ref"] = f"baseline:{ctx.now.astimezone(JST).strftime('%Y-%m-%d')}"
                    n += 1
            save_ledger(ctx, ledger)
    except Exception as e:
        print(f"baseline 失敗({type(e).__name__})", file=sys.stderr)
        return 2
    print(f"baseline: 既存の事象 {n}件を知らせ済みにした / 読めない元 {len(det.errors)}件")
    return 0


def cmd_status(ctx: Ctx) -> int:
    hb = read_prev_heartbeat(ctx)
    try:
        ledger = load_ledger(ctx)
        eps = ledger["episodes"].values()
        summary = {"open": sum(e.get("state") == "open" for e in eps),
                   "open_unnotified": sum(e.get("state") == "open" and e.get("notified_at") is None for e in eps),
                   "resolved": sum(e.get("state") == "resolved" for e in eps)}
    except LedgerError as e:
        summary = {"ledger_error": str(e)}
    print(json.dumps({"heartbeat": hb, "ledger": summary}, ensure_ascii=False, indent=2))
    return 0 if hb and hb.get("result") != "failed" else 2


# ---------------------------------------------------------------- gh と CLI

def default_gh_runner(workflow: str) -> list[dict] | None:
    try:
        r = subprocess.run(
            ["gh", "run", "list", "-R", GH_REPO, "--workflow", workflow, "--limit", "10",
             "--json", "event,conclusion,status,createdAt,databaseId"],
            capture_output=True, text=True, timeout=25)
        if r.returncode != 0:
            return None
        data = json.loads(r.stdout)
        return data if isinstance(data, list) else None
    except Exception:
        return None


def default_state_dir() -> Path:
    env = (os.environ.get("JARVIS_STATE_DIR") or "").strip()
    return Path(env).expanduser() if env else HOME / "git-repos" / ".jarvis_state"


def default_log_root() -> Path:
    env = (os.environ.get("JARVIS_LOG_ROOT") or "").strip()
    return Path(env).expanduser() if env else HOME / "Library" / "Logs"


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="600室 🔴即時通知の見張り（exit 0=新しい🔴あり / 1=なし / 2=見張り失敗）")
    ap.add_argument("--state-dir", help="既定 ~/git-repos/.jarvis_state（JARVIS_STATE_DIR）")
    ap.add_argument("--log-root", help="既定 ~/Library/Logs（JARVIS_LOG_ROOT）")
    ap.add_argument("--now", help="テスト用: 現在時刻 ISO（JST）")
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("check", help="見張り本体（既定）")
    c.add_argument("--dry-run", action="store_true", help="何も書かず結果だけ表示")
    m = sub.add_parser("mark-notified", help="投稿が届いたと確かめた後に『知らせた』を控える")
    m.add_argument("--key", action="append", default=[], help="事象ファイルの key（複数可）")
    m.add_argument("--post-ref", default="", help="Slack の投稿 ref（必須）")
    sub.add_parser("baseline", help="導入時に既存の事象を知らせ済みにする")
    sub.add_parser("status", help="heartbeat と控えの要約")
    return ap


def main(argv: list[str] | None = None, *, gh_runner: Callable[[str], list[dict] | None] | None = None) -> int:
    try:
        args = build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as e:
        return 3 if e.code not in (0, None) else 0  # 引数の誤りは『なし(1)』と区別する
    now = datetime.now(JST)
    if args.now:
        parsed = parse_iso(args.now)
        if parsed is None:
            print("--now を読めない", file=sys.stderr)
            return 3
        now = parsed
    ctx = Ctx(
        state_dir=Path(args.state_dir).expanduser() if args.state_dir else default_state_dir(),
        log_root=Path(args.log_root).expanduser() if args.log_root else default_log_root(),
        now=now, gh_runner=gh_runner or default_gh_runner,
    )
    cmd = args.cmd or "check"
    if cmd == "mark-notified":
        return cmd_mark_notified(ctx, args.key, args.post_ref)
    if cmd == "baseline":
        return cmd_baseline(ctx)
    if cmd == "status":
        return cmd_status(ctx)
    return cmd_check(ctx, dry_run=bool(getattr(args, "dry_run", False)))


if __name__ == "__main__":
    sys.exit(main())
