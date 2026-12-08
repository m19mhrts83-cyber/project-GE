#!/usr/bin/env python3
"""夜の点検（21:10 precheck）の追加分: 114 物件一次判定・116 メール要対応・111 日中便。

`scripts/jarvis_111_night_precheck.py` から呼ばれる（呼び出し口と終了コードの約束はそちら）。
単体でも `--json` / `--at` で判定だけ見られる（終了コードは 111 側と同じ: 0=AI起動 / 1=正常）。

読み取りだけ。標準ライブラリのみ。ネットワークは gh（GitHub Actions の実行履歴の参照）だけ。
送信・DB 書込・Slack 投稿はしない。出力は件数と種類だけ（物件名・宛先などは出さない）。

正常の定義（2026-12-08 時点の実ログ・GHA で確認）:
  114
    a. Mac launchd 11:15 `property-gate-114` のログ gate114_YYYYMMDD_*.log が今日ある・0バイトでない・
       `KURASHIFT_RESULT:` が "ok": true・Traceback なし・最後の「次善策」まで出ている（途中で落ちていない）
    b. launchd の last exit code が 0（今の値しか取れないので、過去日の試し判定では見ない）
    c. GHA `kurashift-re-daily-inquiry`: 今日 failure/cancelled/timed_out なし、
       直近 GHA_114_MAX_GAP_HOURS 時間に完了した実行が1回以上（schedule は 1日4回の予定だが遅延・欠落が多い）
  116
    a. 朝バンドル（Mac `jarvis_morning_mac_refresh.py`）の今日の区切り内に
       `# step:mail_action_slack: exit=0` と `# step:mail_action_health: exit=0`
    b. 05:00 night_triage（T3）の今日の要約 run_YYYYMMDD_*.log（lane=all）がある
    c. 平日: GHA `jarvis-mail-action-noon` が今日 NOON_FROM_HOUR 時以降に post ジョブ success で1回以上
       （朝に走った前日分の遅延便は昼の便に数えない）、今日 failure/cancelled なし
  111 日中便（2026-12-08 追加）
    GHA `jarvis-dashboard-gmail-triage` の取込（triage ジョブ）が、今日 DAYTIME_WINDOW の間に
    1回以上 success（guard で skip された便は数えない）。遅れた便が夜に来ることがあるので、
    窓の終わりを 21:10 ではなく 18:00 にして「その日の日中に一度も取り込めていない」だけを拾う。

読めない・判定できない時は異常（AI を起こす側）に倒す。
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

JST = timezone(timedelta(hours=9))

# ==== 【差し替え】環境ごとに変える値はここだけ（パス・リポ・ラベル・時刻） ====
HOME = Path.home()
GH_REPO = "m19mhrts83-cyber/project-GE"
GATE114_LOG_DIR = HOME / "Library" / "Logs" / "jarvis_property_gate"
GATE114_LAUNCHD_LABEL = "com.matsunoma.jarvis.property-gate-114"
GATE114_DUE = (11, 15)  # launchd の定刻（時, 分）
GATE114_GRACE_MIN = 60  # 定刻からこれだけ過ぎてもログが無ければ異常
NIGHT_TRIAGE_DIR = HOME / "Library" / "Logs" / "jarvis_night_triage"
MORNING_LOG = NIGHT_TRIAGE_DIR / "mac_morning_refresh.out.log"
MORNING_DUE_HOUR = 8  # 朝バンドル（05:00 開始）をこの時刻までに終えている前提
GHA_114_WORKFLOW = "kurashift-re-daily-inquiry.yml"
GHA_114_MAX_GAP_HOURS = 30
GHA_116_NOON_WORKFLOW = "jarvis-mail-action-noon.yml"
NOON_FROM_HOUR = 11  # これより前に走った便は昼の便に数えない
NOON_DUE_HOUR = 15  # この時刻を過ぎたら昼の便が無いのを異常にする
NOON_WEEKDAYS = (0, 1, 2, 3, 4)  # 月〜金（cron と Mac 定刻キックが平日だけ）
TRIAGE_WORKFLOW = "jarvis-dashboard-gmail-triage.yml"
DAYTIME_WINDOW = (9, 18)  # 111 日中便を数える時間帯 [開始, 終了) 時
GH_LIMIT = 60
GH_BUDGET_SEC = 55  # gh 呼び出し全体の持ち時間（Orca の precheck は 90 秒で切れる）。超えたら読めない＝異常
# ==== 差し替えここまで ====

BAD_CONCLUSIONS = ("failure", "cancelled", "timed_out", "startup_failure")
Result = tuple[list[str], list[str]]  # (異常の理由, 参考の理由)


def _jst(created: str) -> datetime:
    return datetime.fromisoformat(created.replace("Z", "+00:00")).astimezone(JST)


def _due(now: datetime, hour: int, minute: int = 0) -> datetime:
    return now.replace(hour=hour, minute=minute, second=0, microsecond=0)


# ---- 114 ----


def check_114_log(files: list[tuple[str, str]], now: datetime) -> Result:
    """files: 今日の gate114_YYYYMMDD_HHMMSS.log（now 以前）の (名前, 本文)。"""
    due = _due(now, *GATE114_DUE) + timedelta(minutes=GATE114_GRACE_MIN)
    if not files:
        if now < due:
            return [], ["114: 定刻前（ログ確認は定刻後）"]
        return ["114: 今日の定時ログなし（11:15 が動いていない）"], []
    text = sorted(files)[-1][1]
    if not text.strip():
        return ["114: 最新ログが0バイト（読めない）"], []
    ab: list[str] = []
    if "Traceback" in text:
        ab.append("114: ログに Traceback")
    results = []
    for m in re.finditer(r"^KURASHIFT_RESULT:(\{.*\})\s*$", text, re.M):
        try:
            results.append(json.loads(m.group(1)))
        except Exception:
            ab.append("114: KURASHIFT_RESULT を読めない")
    if not results:
        ab.append("114: KURASHIFT_RESULT の行なし（振分が終わっていない）")
    elif not all(r.get("ok") for r in results):
        ab.append("114: KURASHIFT_RESULT が ok でない")
    if "次善策" not in text:
        ab.append("114: ログが最後まで出ていない（途中で停止の可能性）")
    return ab, []


def check_114_launchd(text: str | None, live: bool) -> Result:
    """`launchctl print gui/<uid>/<label>` の出力。live=False（過去日の試し判定）は見ない。"""
    if not live:
        return [], ["114: launchd の終了コードは今の値だけ（過去日は見ない）"]
    if text is None:
        return ["114: launchd を読めない（未登録の可能性）"], []
    m = re.search(r"last exit code = (-?\d+)", text)
    if not m:
        return [], ["114: launchd の last exit code なし（まだ1回も動いていない可能性）"]
    if int(m.group(1)) != 0:
        return [f"114: launchd の last exit code={m.group(1)}"], []
    return [], []


def check_114_gha(runs: list[dict] | None, now: datetime) -> Result:
    """runs: [{status, conclusion, createdAt}]（now 以前に作られたもの）。"""
    if runs is None:
        return ["114 GHA: 取得失敗（確かめられない）"], []
    ab: list[str] = []
    today = now.date()
    try:
        timed = [(_jst(r["createdAt"]), r) for r in runs]
    except Exception:
        return ["114 GHA: 時刻を読めない"], []
    timed = [(t, r) for t, r in timed if t <= now]
    bad = sum(1 for t, r in timed if t.date() == today and r.get("conclusion") in BAD_CONCLUSIONS)
    if bad:
        ab.append(f"114 GHA: 今日 failure/cancelled が{bad}件")
    since = now - timedelta(hours=GHA_114_MAX_GAP_HOURS)
    done = [t for t, r in timed if t >= since and r.get("status") == "completed"
            and r.get("conclusion") == "success"]
    if not done:
        ab.append(f"114 GHA: 直近{GHA_114_MAX_GAP_HOURS}時間に成功した実行なし")
    return ab, []


# ---- 116 ----


def morning_block_today(text: str, today_iso: str) -> str | None:
    """朝バンドルのログから今日の区切り（start〜次の start）を全部つないで返す。無ければ None。"""
    parts = re.split(r"^(?=# morning_mac_refresh start )", text, flags=re.M)
    todays = [p for p in parts if p.startswith(f"# morning_mac_refresh start {today_iso}")]
    return "\n".join(todays) if todays else None


def check_116_morning(text: str | None, now: datetime) -> Result:
    if now < _due(now, MORNING_DUE_HOUR):
        return [], ["116朝: 朝バンドルの時刻前"]
    if text is None:
        return ["116朝: 朝バンドルのログを読めない"], []
    block = morning_block_today(text, now.strftime("%Y-%m-%d"))
    if block is None:
        return ["116朝: 今日の朝バンドルの実行なし"], []
    ab: list[str] = []
    for step in ("mail_action_slack", "mail_action_health"):
        hits = re.findall(rf"^# step:{step}: exit=(\S+)", block, re.M)
        if not hits:
            ab.append(f"116朝: {step} の記録なし")
        elif hits[-1] != "0":
            ab.append(f"116朝: {step} が exit!=0")
    return ab, []


def check_116_night_triage(files: list[tuple[str, str]], now: datetime) -> Result:
    """files: 今日の night_triage 要約 run_YYYYMMDD_HHMMSS.log（JSON）。lane=all が1件以上で正常。"""
    if now < _due(now, MORNING_DUE_HOUR):
        return [], ["116夜明け: night_triage の時刻前"]
    if not files:
        return ["116夜明け: 今日の night_triage 要約なし（05:00 が動いていない）"], []
    lanes = []
    for _name, text in files:
        try:
            lanes.append(json.loads(text).get("lane"))
        except Exception:
            lanes.append(None)
    if "all" not in lanes:
        return ["116夜明け: night_triage（lane=all）の要約なし／読めない"], []
    return [], []


def check_116_noon(runs: list[dict] | None, now: datetime,
                   jobs_of: Callable[[dict], dict[str, str] | None]) -> Result:
    """平日だけ。runs: noon workflow の実行履歴。jobs_of(run) -> {ジョブ名: conclusion} | None。"""
    if now.weekday() not in NOON_WEEKDAYS:
        return [], ["116昼: 休日は対象外"]
    if now < _due(now, NOON_DUE_HOUR):
        return [], ["116昼: 確認は15時以降"]
    if runs is None:
        return ["116昼 GHA: 取得失敗（確かめられない）"], []
    ab: list[str] = []
    try:
        todays = [r for r in runs if _jst(r["createdAt"]).date() == now.date()
                  and _jst(r["createdAt"]) <= now]
    except Exception:
        return ["116昼 GHA: 時刻を読めない"], []
    bad = sum(1 for r in todays if r.get("conclusion") in BAD_CONCLUSIONS)
    if bad:
        ab.append(f"116昼 GHA: 今日 failure/cancelled が{bad}件")
    posted = False
    for r in todays:
        if _jst(r["createdAt"]).hour < NOON_FROM_HOUR or r.get("conclusion") != "success":
            continue
        jobs = jobs_of(r)
        if jobs is None:
            ab.append("116昼 GHA: ジョブを読めない")
            continue
        if jobs.get("post") == "success":
            posted = True
            break
    if not posted:
        ab.append("116昼 GHA: 今日の昼の投稿（post success）なし")
    return ab, []


# ---- 111 日中便 ----


def check_111_daytime(runs: list[dict] | None, now: datetime,
                      jobs_of: Callable[[dict], dict[str, str] | None]) -> Result:
    start_h, end_h = DAYTIME_WINDOW
    if now < _due(now, end_h):
        return [], ["111日中便: 窓の終わり前"]
    if runs is None:
        return ["111日中便: GHA 取得失敗（確かめられない）"], []
    ab: list[str] = []
    try:
        cands = [r for r in runs if _jst(r["createdAt"]).date() == now.date()
                 and start_h <= _jst(r["createdAt"]).hour < end_h]
    except Exception:
        return ["111日中便: 時刻を読めない"], []
    ok = 0
    for r in cands:
        if r.get("conclusion") != "success":
            continue
        jobs = jobs_of(r)
        if jobs is None:
            ab.append("111日中便: ジョブを読めない")
            continue
        if jobs.get("triage") == "success":
            ok += 1
    if not ok and not ab:
        ab.append(f"111日中便: 今日 {start_h}〜{end_h}時に取込の成功が0回")
    elif not ok:
        ab.append(f"111日中便: 今日 {start_h}〜{end_h}時に取込の成功を確かめられない")
    return ab, []


# ---- 読み取り（副作用なし） ----


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def _dated_files(directory: Path, prefix: str, now: datetime) -> list[tuple[str, str]]:
    """prefix_YYYYMMDD_HHMMSS.log のうち今日・now 以前のもの。読めないものは本文を空にする。"""
    today = now.strftime("%Y%m%d")
    out = []
    for p in sorted(directory.glob(f"{prefix}_{today}_*.log")):
        m = re.match(rf"{prefix}_(\d{{8}})_(\d{{6}})", p.name)
        if not m:
            continue
        t = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=JST)
        if t > now:
            continue
        try:
            out.append((p.name, _read(p)))
        except Exception:
            out.append((p.name, ""))
    return out


class Gh:
    """gh の読み取りだけ（run list / run view --json jobs）。結果は1回の点検の中でだけ覚える。"""

    def __init__(self, repo: str = GH_REPO, budget_sec: float = GH_BUDGET_SEC):
        self.repo = repo
        self._deadline = time.monotonic() + budget_sec
        self._runs: dict[str, list[dict] | None] = {}
        self._jobs: dict[int, dict[str, str] | None] = {}

    def _timeout(self) -> float | None:
        """残りの持ち時間（1回最大25秒）。使い切っていたら None（呼ばずに読めない扱い）。"""
        left = self._deadline - time.monotonic()
        return min(25.0, left) if left > 1 else None

    def runs(self, workflow: str) -> list[dict] | None:
        if workflow not in self._runs:
            to = self._timeout()
            if to is None:
                return None
            try:
                r = subprocess.run(
                    ["gh", "run", "list", "-R", self.repo, "--workflow", workflow,
                     "--limit", str(GH_LIMIT),
                     "--json", "databaseId,event,status,conclusion,createdAt"],
                    capture_output=True, text=True, timeout=to,
                )
                self._runs[workflow] = json.loads(r.stdout) if r.returncode == 0 else None
            except Exception:
                self._runs[workflow] = None
        return self._runs[workflow]

    def jobs(self, run: dict) -> dict[str, str] | None:
        rid = run.get("databaseId")
        if rid is None:
            return None
        if rid not in self._jobs:
            to = self._timeout()
            if to is None:
                return None
            try:
                r = subprocess.run(
                    ["gh", "run", "view", str(rid), "-R", self.repo, "--json", "jobs"],
                    capture_output=True, text=True, timeout=to,
                )
                if r.returncode != 0:
                    self._jobs[rid] = None
                else:
                    self._jobs[rid] = {
                        j.get("name", ""): j.get("conclusion") or ""
                        for j in json.loads(r.stdout).get("jobs", [])
                    }
            except Exception:
                self._jobs[rid] = None
        return self._jobs[rid]


def _launchctl_print() -> str | None:
    try:
        import os

        r = subprocess.run(
            ["launchctl", "print", f"gui/{os.getuid()}/{GATE114_LAUNCHD_LABEL}"],
            capture_output=True, text=True, timeout=10,
        )
        return r.stdout if r.returncode == 0 else None
    except Exception:
        return None


def collect(now: datetime, gh: Gh | None = None, live: bool = True) -> list[Result]:
    """114・116・111日中便の判定結果。live=False は過去日の試し判定（今の値しか取れないものは見ない）。"""
    gh = gh or Gh()
    try:
        morning = _read(MORNING_LOG)
    except Exception:
        morning = None
    night = []
    try:
        night = _dated_files(NIGHT_TRIAGE_DIR, "run", now)
    except Exception:
        pass
    try:
        gate = _dated_files(GATE114_LOG_DIR, "gate114", now)
    except Exception:
        gate = []
    return [
        check_114_log(gate, now),
        check_114_launchd(_launchctl_print() if live else None, live),
        check_114_gha(gh.runs(GHA_114_WORKFLOW), now),
        check_116_morning(morning, now),
        check_116_night_triage(night, now),
        check_116_noon(gh.runs(GHA_116_NOON_WORKFLOW), now, gh.jobs),
        check_111_daytime(gh.runs(TRIAGE_WORKFLOW), now, gh.jobs),
    ]


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    ap = argparse.ArgumentParser(description="114・116・111日中便の夜の点検だけ（exit 0=AI起動 / 1=正常）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--at", help="試し判定の時刻 JST（例 2026-12-07T21:10）。過去日は今の値しか取れない所を見ない")
    try:
        args = ap.parse_args(sys.argv[1:] if argv is None else argv)
        now = datetime.now(JST)
        live = True
        if args.at:
            now = datetime.fromisoformat(args.at).replace(tzinfo=JST)
            live = abs((datetime.now(JST) - now).total_seconds()) < 600
        results = collect(now, live=live)
        ab = [x for a, _ in results for x in a]
        un = [x for _, u in results for x in u]
        code = 0 if ab else 1
        reasons = (ab or ["すべて正常"]) + un
    except SystemExit:
        return 0
    except Exception as e:
        code, reasons = 0, [f"例外: {type(e).__name__}（確かめられない）"]
    if args.json:
        print(json.dumps({"exit": code, "run_ai": code == 0, "reasons": reasons}, ensure_ascii=False))
    else:
        print("要対応(AI起動)" if code == 0 else "正常(AIスキップ)")
        for r in reasons:
            print(f"- {r}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
