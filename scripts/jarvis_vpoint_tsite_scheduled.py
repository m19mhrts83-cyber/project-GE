#!/usr/bin/env python3
"""Vポイント Tサイト履歴の定期取得（毎月24日朝・窓C前日）の包み役（614・2026-11-25）。

本体の取得は scripts/jarvis_vpoint_tsite_fetch.py（V会員番号＋メールOTP。OTP は Gmail API が読む）。
ここは次の4点だけを足す。取得そのものは変えない。
  1. 停止スイッチ JARVIS_VPOINT_TSITE_FETCH_DISABLE=1
  2. 1日1回ガード（成功済み・試行上限の日は何もしない）。再試行は1日1回まで（最初＋再試行1回）
  3. OTP が届かない・認証が通らない時は「認証待ち」として止まる（再試行しない＝OTP メールを増やさない）
  4. 止まった時は #ops に1日1回だけ知らせる。定例（jarvis_vpoint_routine.py）は壊さない
成功の判定は「終了コード0」かつ「当日分の履歴ファイルを読み戻せた」こと。

Tサイトが成功した回の直後に、同じ日の Vpass 残高（基準日つき・OTPなし）も1回取る（2026-12-02・松野さんの決定）。
基準日が同日になり、Tサイト残高との照合が成り立つ。Vpass 側の失敗・古さは Tサイトの成否・終了コードに影響させず、
理由を run 状態の vpass に残すだけ（#ops には出さない）。24日に取れなかった時は、窓C（25日〜）の定例が従来どおり取り直す。
停止スイッチ JARVIS_VPASS_BALANCE_DISABLE=1。

🔴 を #ops に出した後に履歴が取れたら、🟢 を1回だけ出す（close_recovered・2026-12-28 アイテム589）。
手で取り直した時はこのスクリプトを通らないので、窓Cの定例（jarvis_vpoint_routine.py）からも毎回呼ぶ。
🟢 が無いと、直っていても /kpi/red の赤が最後の赤から8日残る。

Mac がスリープで朝に動かなかった時は、launchd の StartCalendarInterval が復帰時に1回実行する
（既存の時刻指定ジョブと同じ。新しい常駐は作らない）。

使い方:
  python scripts/jarvis_vpoint_tsite_scheduled.py            # 本番（launchd ランナーから）
  python scripts/jarvis_vpoint_tsite_scheduled.py --dry-run  # 取得せず、何をするかだけ表示
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_vpass_balance_fetch as vpass614  # noqa: E402
from car_loan.chrome_cdp import stop_cdp_chrome  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
STATE_DIR = REPO / ".jarvis_state"
RUN_STATE = STATE_DIR / "vpoint_tsite_fetch_run.json"
HISTORY_PREFIX = "vpoint_tsite_history_"
FETCH_SCRIPT = REPO / "scripts" / "jarvis_vpoint_tsite_fetch.py"
SLACK_POST = REPO / "scripts" / "jarvis_slack_webhook_post.py"
PRIVATE_ENV = REPO / ".env.jarvis_private"
VPASS_SCRIPT = REPO / "scripts" / "jarvis_vpass_balance_fetch.py"
VPASS_TIMEOUT_SEC = 240

MAX_ATTEMPTS = 2  # 最初の1回＋再試行1回（1日あたり）
RETRY_WAIT_SEC = 600
FETCH_TIMEOUT_SEC = 600
# tsite_fetch.py の PROFILE / CDP_PORT と同じ（一致はテストで確かめる）
FETCH_PROFILE = Path.home() / ".jarvis_state" / "chrome_vpoint_tsite"
FETCH_CDP_PORT = 9236

# tsite_fetch.py が出す、認証まわりで止まった時の文言
AUTH_WAIT_MARKERS = (
    "OTP を取得できませんでした",
    "ログイン未完了のまま",
    "本人認証",
)


def now_jst() -> datetime:
    return datetime.now(JST)


def load_dotenv(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.is_file():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def disabled(env: dict[str, str]) -> bool:
    v = os.environ.get("JARVIS_VPOINT_TSITE_FETCH_DISABLE") or env.get(
        "JARVIS_VPOINT_TSITE_FETCH_DISABLE", ""
    )
    return v.strip() == "1"


def load_state(path: Path | None = None) -> dict[str, Any]:
    path = path or RUN_STATE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state: dict[str, Any], path: Path | None = None) -> None:
    path = path or RUN_STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def should_run(state: dict[str, Any], today: str) -> tuple[bool, str]:
    """今日これ以上取りに行くか。(行く?, 理由)"""
    if state.get("date") != today:
        return True, "new_day"
    if state.get("status") == "ok":
        return False, "already_ok_today"
    if state.get("status") == "auth_wait":
        return False, "auth_wait_today"
    if int(state.get("attempts") or 0) >= MAX_ATTEMPTS:
        return False, "attempts_exhausted"
    return True, "retry_today"


def classify_failure(returncode: int | None, output: str, timed_out: bool) -> str:
    """'auth_wait'（認証待ち・再試行しない）か 'failed'（再試行の対象）。"""
    if not timed_out and any(m in output for m in AUTH_WAIT_MARKERS):
        return "auth_wait"
    return "failed"


def history_readback_ok(today: str, state_dir: Path | None = None) -> bool:
    """当日分の履歴ファイルを読み戻し、取得日が今日で、履歴の行があること（残高だけは不可）。"""
    state_dir = state_dir or STATE_DIR
    path = state_dir / f"{HISTORY_PREFIX}{today.replace('-', '')}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not str(data.get("fetched_at") or "").startswith(today):
        return False
    return bool(data.get("key_entries")) or bool(data.get("history_rows"))


def ops_text(status: str, today: str, attempts: int) -> str:
    if status == "auth_wait":
        head = "【ops】Vポイント Tサイト履歴の定期取得が認証待ちで止まりました"
        sig = "判定: 🟡 認証待ち（確認コードが届かない／認証が通らない）"
        nxt = "次の手: 松野さんが『Tサイト取って』で取り直す（コードは本人メールを読むだけ）"
    else:
        head = "【ops】Vポイント Tサイト履歴の定期取得に失敗しました"
        sig = f"判定: 🔴 失敗（{attempts}回試して取れず）"
        nxt = "次の手: 窓C（25日〜）の付与サマリは部分成功のまま。『Tサイト取って』で取り直す"
    return (
        f"{head}\n{sig}\n日付: {today}\n{nxt}\n"
        "ログ: ~/Library/Logs/jarvis_vpoint_tsite_fetch/"
    )


def post_ops(text: str) -> bool:
    """#ops に1回。失敗しても本体は止めない。"""
    try:
        r = subprocess.run(
            [sys.executable, str(SLACK_POST), "--channel", "ops", "--agent", "614", "--text", text],
            cwd=str(REPO),
            timeout=60,
            capture_output=True,
            text=True,
        )
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def red_since(state: dict[str, Any]) -> str | None:
    """#ops に 🔴 を出したまま、まだ 🟢 を出していない時の、赤の時刻（ISO）。無ければ None。"""
    if "red_at" in state:
        return state["red_at"] or None
    # red_at を持たない古い記録（2026-12-24 の失敗まで）
    if state.get("status") == "failed" and state.get("ops_notified"):
        return state.get("updated_at") or None
    return None


def history_after(since: str, state_dir: Path | None = None) -> datetime | None:
    """since より後に取れた、行のある履歴の取得時刻（いちばん新しい物）。無ければ None。"""
    try:
        red = datetime.fromisoformat(since)
    except (TypeError, ValueError):
        return None
    found: list[datetime] = []
    for path in (state_dir or STATE_DIR).glob(f"{HISTORY_PREFIX}*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            at = datetime.fromisoformat(str(data["fetched_at"]))
            if at > red and (data.get("key_entries") or data.get("history_rows")):
                found.append(at)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return max(found, default=None)


def recovered_text(red_at: str, got: datetime) -> str:
    # 見出しは jarvis_red_streaks.py の ALIASES で失敗の見出しと同じ信号になる（一致はテストで確かめる）
    return (
        "【ops】Vポイント Tサイト履歴の定期取得が失敗から戻りました\n"
        "判定: 🟢 履歴を取り直せた\n"
        f"失敗: {red_at[:10]} → 取得できた日: {got.astimezone(JST).date().isoformat()}\n"
        "次の定期取得: 毎月24日 08:30"
    )


def close_recovered() -> str:
    """🔴 の後に履歴が取れていれば 🟢 を1回だけ出す。戻り値は none／still_red／sent／send_failed。"""
    state = load_state()
    red_at = red_since(state)
    if not red_at:
        return "none"
    got = history_after(red_at)
    if got is None:
        return "still_red"
    if not post_ops(recovered_text(red_at, got)):
        return "send_failed"  # red_at を残し、次の回で出し直す
    state["red_at"] = None
    state["recovered_at"] = now_jst().isoformat(timespec="seconds")
    save_state(state)
    return "sent"


def run_fetch() -> tuple[int | None, str, bool]:
    """tsite_fetch.py を1回。(終了コード, 出力の末尾, タイムアウトか)。出力に実額が混じるので呼び出し側はログに出さない。"""
    try:
        r = subprocess.run(
            [sys.executable, "-u", str(FETCH_SCRIPT)],
            cwd=str(REPO),
            timeout=FETCH_TIMEOUT_SEC,
            capture_output=True,
            text=True,
        )
        return r.returncode, (r.stdout or "") + (r.stderr or ""), False
    except subprocess.TimeoutExpired as exc:
        # 時間切れは子を強制終了するので、子の「終了時に Chrome を閉じる」が働かない。
        # 残すと再試行が同じ止まった Chrome につながるため、ここで閉じる
        try:
            stop_cdp_chrome(FETCH_PROFILE, FETCH_CDP_PORT, force=False, quiet=True)
        except Exception:  # noqa: BLE001
            pass
        out = exc.stdout or b""
        return None, out.decode("utf-8", "replace") if isinstance(out, bytes) else out, True
    except OSError as exc:
        return None, str(exc), False


def last_step(output: str) -> str:
    """最後に通った段の名前だけ（英小文字・数字・_）。画面の文言や金額はログに出さない。"""
    steps = re.findall(r"^📎 段: ([a-z0-9_]+)\s*$", output, re.M)
    return steps[-1] if steps else "不明"


def vpass_disabled(env: dict[str, str]) -> bool:
    v = os.environ.get("JARVIS_VPASS_BALANCE_DISABLE") or env.get("JARVIS_VPASS_BALANCE_DISABLE", "")
    return v.strip() == "1"


def run_vpass_balance(started: datetime) -> dict[str, Any]:
    """Vpass 残高を1回取り、今回の取得か・基準日が新しいかを確かめる（成功の定義は定例と同じ assess_fetch）。

    戻り値は {status, code, reason}。残高の実額は含めない。"""
    returncode: int | None = None
    error: str | None = None
    try:
        r = subprocess.run(
            [sys.executable, "-u", str(VPASS_SCRIPT)],
            cwd=str(REPO), timeout=VPASS_TIMEOUT_SEC, capture_output=True, text=True,
        )
        returncode = r.returncode
    except subprocess.TimeoutExpired:
        error = "timeout"
    except OSError as exc:
        error = type(exc).__name__
    rec = vpass614.load_saved(STATE_DIR / "vpoint_vpass_balance.json")
    a = vpass614.assess_fetch(
        returncode=returncode, error=error, rec=rec, not_before=started.replace(microsecond=0)
    )
    return {"status": a["status"], "code": a["code"], "reason": a["reason"]}


def log(msg: str) -> None:
    print(f"{now_jst().strftime('%Y-%m-%d %H:%M:%S %z')} {msg}", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Tサイト履歴の定期取得（窓C前日）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--retry-wait-sec", type=int, default=RETRY_WAIT_SEC)
    args = ap.parse_args(argv)

    env = load_dotenv(PRIVATE_ENV)
    if disabled(env):
        log("停止: JARVIS_VPOINT_TSITE_FETCH_DISABLE=1")
        return 0

    today = now_jst().strftime("%Y-%m-%d")
    state = load_state()
    go, why = should_run(state, today)
    if not go:
        log(f"skip: {why}")
        return 0
    if args.dry_run:
        log(f"dry-run: 取得する予定（{why}）")
        log("dry-run: 成功したら続けて Vpass 残高も取る予定" + ("（停止スイッチで無効）" if vpass_disabled(env) else ""))
        return 0

    attempts = int(state.get("attempts") or 0) if state.get("date") == today else 0
    status = "failed"
    while attempts < MAX_ATTEMPTS:
        attempts += 1
        log(f"取得 {attempts}/{MAX_ATTEMPTS}")
        rc, out, timed_out = run_fetch()
        if rc == 0 and history_readback_ok(today):
            status = "ok"
            log("OK: 当日分の履歴を読み戻せた")
            break
        status = classify_failure(rc, out, timed_out)
        # 出力には実額が混じり得る。ログには終了コードと分類だけ書く
        log(f"NG: exit={rc} timeout={timed_out} 最後の段={last_step(out)} → {status}")
        if status == "auth_wait":
            break
        if attempts < MAX_ATTEMPTS:
            time.sleep(max(0, args.retry_wait_sec))

    new_state: dict[str, Any] = {
        "date": today,
        "attempts": attempts,
        "status": status,
        "updated_at": now_jst().isoformat(timespec="seconds"),
        "ops_notified": bool(state.get("ops_notified")) if state.get("date") == today else False,
        "red_at": red_since(state),  # まだ 🟢 を出していない赤は、月をまたいでも引き継ぐ
    }
    if status == "ok":
        new_state["last_ok_at"] = new_state["updated_at"]
    else:
        new_state["last_ok_at"] = state.get("last_ok_at")
        if not new_state["ops_notified"]:
            new_state["ops_notified"] = post_ops(ops_text(status, today, attempts))
            log(f"#ops 通知: {'送信' if new_state['ops_notified'] else '送れず'}")
            if status == "failed" and new_state["ops_notified"]:
                new_state["red_at"] = new_state["updated_at"]
    save_state(new_state)
    if status == "ok" and new_state["red_at"]:
        log(f"復旧の 🟢: {close_recovered()}")
        new_state = load_state()
    if status == "ok" and not vpass_disabled(env):
        # Tサイトが成功した直後に同じ日の Vpass 残高。ここでの失敗・例外は Tサイトの結果を変えない
        started = now_jst()
        try:
            res = run_vpass_balance(started)
        except Exception as exc:  # noqa: BLE001
            res = {"status": "failed", "code": "unexpected_error",
                   "reason": f"想定外のエラー（{type(exc).__name__}）"}
        log(f"Vpass残高: {res['status']}（{res['code']}）")  # 理由・残高はログに書かない
        new_state["vpass"] = {**res, "at": now_jst().isoformat(timespec="seconds")}
        save_state(new_state)
    return 0 if status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
