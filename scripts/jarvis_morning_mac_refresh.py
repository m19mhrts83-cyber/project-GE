#!/usr/bin/env python3
"""
Mac 必須の最新化バンドル（朝オープン裏実行・1日1回）。

夜間フルクラウド化はしない。クラウドできるものは GHA 任せ、
OneDrive path／ローカル依存は Mac 起床後にまとめて追従する。
gmail 取込後に partner レーンの未返信キャッチアップ（night_triage --lane partner）も行う。

  python scripts/jarvis_morning_mac_refresh.py
  python scripts/jarvis_morning_mac_refresh.py --dry-run
  python scripts/jarvis_morning_mac_refresh.py --force
  python scripts/jarvis_morning_mac_refresh.py --with-line   # CHRLINE／オプチャ（重い・任意）

環境変数:
  JARVIS_MORNING_WITH_LINE=1 … --with-line 相当（launchd からオプトイン）
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
STATE = REPO / ".jarvis_state" / "night_triage"
LAST_REFRESH_PATH = STATE / "last_mac_morning_refresh_date"
# 実行中ロック（2026-11-19）: launchd が120秒ごとに朝オープンを起動し、本日済の印は
# バンドル完走後にしか付かないため、長いバンドルの途中で次々に起動して 116 などを
# 二重投稿していた（11/18・11/19 朝に約13分で11回）。走っている間は後続を即終了させる。
RUN_LOCK_PATH = STATE / "mac_morning_refresh.lock"
_RUN_LOCK_FD: Any = None
LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_night_triage"
PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"
MANUAL_DIR = (
    REPO
    / "215_kamiooya"
    / "C1_cursor"
    / "1b_Cursorマニュアル"
)
GMAIL_SCRIPT = MANUAL_DIR / "gmail_to_yoritoori.py"
CATCHUP = REPO / "scripts" / "jarvis_triage_yoritoori_catchup.py"
GMAIL_READ_CATCHUP = REPO / "scripts" / "jarvis_triage_gmail_read_catchup.py"
INTENT_SYNC = REPO / "scripts" / "jarvis_intent_from_journal_chat.py"
PUSH = REPO / "scripts" / "jarvis_dashboard_push.py"
KURASHIFT_GROK_MATCH = REPO / "scripts" / "jarvis_kurashift_property_mail_match.py"
KURASHIFT_S1_EVIDENCE = REPO / "scripts" / "jarvis_kurashift_s1_evidence_to_drive.py"
PROPERTY_GATE_DEGRADED = REPO / "scripts" / "jarvis_property_gate_degraded.py"
GROK_BUCHO_APPLY = REPO / "scripts" / "jarvis_grok_bucho_mail_apply.py"
BUCHO_INBOX_POLL = REPO / "scripts" / "jarvis_bucho_inbox_poll.py"
TODOIST_COMMENT_INBOX = REPO / "scripts" / "jarvis_todoist_comment_inbox.py"
TODOIST_API = REPO / "scripts" / "jarvis_todoist_api.py"
WEATHER_MORNING_BRIEF = REPO / "scripts" / "jarvis_weather_morning_brief.py"
GROK_REPAIR_APPLY = REPO / "scripts" / "jarvis_grok_repair_mail_apply.py"
MGMT_REPLY_APPLY = REPO / "scripts" / "jarvis_grok_mgmt_reply_apply.py"
GLUCON_MATERIALS_IMPORT = REPO / "scripts" / "jarvis_glucon_materials_from_drive.py"
CARD_FEE_RESOURCE_OUTBOX = REPO / "scripts" / "jarvis_card_fee_resource_outbox.py"
KURASHIFT_VENDOR_SYNC = REPO / "scripts" / "jarvis_kurashift_vendor_sync.py"
VENDOR_OUTREACH_STALL = REPO / "scripts" / "jarvis_vendor_outreach_stall_runner.py"
KURASHIFT_INQUIRY_POLL = REPO / "scripts" / "jarvis_kurashift_re_inquiry.py"
KURASHIFT_RE_DAILY_DIGEST = REPO / "scripts" / "jarvis_kurashift_re_daily_digest.py"
AGENT_TEAM_DAILY_DIGEST = REPO / "scripts" / "jarvis_agent_team_daily_digest.py"
KURASHIFT_RE_CLEANUP = REPO / "scripts" / "jarvis_kurashift_re_cleanup.py"
KURASHIFT_OBSIDIAN_PICK_SYNC = REPO / "scripts" / "jarvis_kurashift_obsidian_pick_sync.py"
MEETING_MINUTES_CURATE = REPO / "scripts" / "jarvis_meeting_minutes_curate.py"
VENDOR_REPLY_TRIAGE = REPO / "scripts" / "jarvis_kurashift_vendor_reply_triage.py"
MAIL_ACTION_SLACK = REPO / "scripts" / "jarvis_mail_action_slack_post.py"
SLACK_REPORT_FB_POLL = REPO / "scripts" / "jarvis_slack_report_fb_poll.py"
COMMENT_DISPATCH = REPO / "scripts" / "jarvis_comment_dispatch.py"
VENDOR_CATCHUP = REPO / "scripts" / "jarvis_triage_vendor_catchup.py"
POC = REPO / "line_unofficial_poc"
RUN_PATCH = POC / "run_patch.sh"
ZAIM_WEEKLY_STATE = REPO / ".jarvis_state" / "zaim_csv_weekly.json"
ZAIM_WEEKLY_RUNNER = REPO / "launchd" / "zaim_csv_weekly_runner.sh"
ZAIM_LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_zaim"
WESTUDY_GDRIVE_STATE = REPO / ".jarvis_state" / "westudy_gdrive_weekly.json"
WESTUDY_GDRIVE_RUNNER = REPO / "launchd" / "westudy_gdrive_archive_runner.sh"
WESTUDY_GDRIVE_LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_westudy_gdrive"
PORTFOLIO_WEEKLY_STATE = REPO / ".jarvis_state" / "portfolio_weekly.json"
PORTFOLIO_WEEKLY_RUNNER = REPO / "launchd" / "portfolio_weekly_runner.sh"
PORTFOLIO_LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_portfolio"
ETC_MONTHLY_STATE = REPO / ".jarvis_state" / "etc_monthly.json"
ETC_REBATE_RUNNER = REPO / "launchd" / "etc_rebate_monthly_runner.sh"
ETC_REBATE_LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_etc_rebate"
VPOINT_MONTHLY_STATE = REPO / ".jarvis_state" / "vpoint_monthly.json"
TEIKI_BARAI_STATE = REPO / ".jarvis_state" / "teiki_barai_chance.json"
CARD_BENEFIT_RUNNER = REPO / "launchd" / "card_benefit_monthly_runner.sh"
CARD_BENEFIT_LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_card_benefit"
VPOINT_ROUTINE_RUNNER = REPO / "launchd" / "vpoint_routine_runner.sh"
VPOINT_ROUTINE_LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_vpoint_routine"
TEIKI_DRAW_RUNNER = REPO / "launchd" / "teiki_draw_runner.sh"
TEIKI_DRAW_LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_teiki"
FAMILY_JOURNAL_STATE = REPO / ".jarvis_state" / "family_journal_weekly.json"
FAMILY_JOURNAL_RUNNER = REPO / "launchd" / "family_journal_weekly_runner.sh"
FAMILY_JOURNAL_LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_family_journal"
APP_DEV_CARDS = REPO / "scripts" / "jarvis_app_dev_cards_morning.py"
APP_DEV_TODOIST = REPO / "scripts" / "jarvis_app_dev_todoist_sync.py"
APP_DEV_QUEUE = REPO / "scripts" / "jarvis_app_dev_queue.py"
KARATE_ADVISOR_SYNC = REPO / "scripts" / "jarvis_karate_advisor_sync.py"
PARTNER_111_NIGHT_STATE = REPO / ".jarvis_state" / "partner_111_night.json"
PARTNER_111_NIGHT_RUNNER = REPO / "launchd" / "partner_111_night_runner.sh"
PARTNER_111_NIGHT_LOG = Path.home() / "Library" / "Logs" / "jarvis_partner_111_night"
GMAIL_TOKEN_HEALTH = REPO / "scripts" / "jarvis_gmail_token_health.py"
LOOPWARE_STATUS = REPO / "scripts" / "jarvis_loopware_status.py"


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def today_jst() -> str:
    return datetime.now(JST).strftime("%Y-%m-%d")


def py_exe() -> str:
    return str(PY) if PY.is_file() else sys.executable


def already_refreshed_today() -> bool:
    if not LAST_REFRESH_PATH.is_file():
        return False
    try:
        return LAST_REFRESH_PATH.read_text(encoding="utf-8").strip() == today_jst()
    except OSError:
        return False


def acquire_run_lock(path: Path | None = None) -> bool:
    """同時に1本だけ走らせる。取れなければ False（別のバンドルが実行中）。

    flock なのでプロセスが落ちれば OS が自動で外す（古いロックが残らない）。
    """
    global _RUN_LOCK_FD
    path = path or RUN_LOCK_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = open(path, "a+", encoding="utf-8")
    try:
        fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fd.close()
        return False
    fd.seek(0)
    fd.truncate()
    fd.write(f"{os.getpid()} {now_iso()}\n")
    fd.flush()
    _RUN_LOCK_FD = fd
    return True


def mark_refreshed_today() -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    LAST_REFRESH_PATH.write_text(today_jst() + "\n", encoding="utf-8")


def run_step(
    name: str,
    cmd: list[str],
    *,
    cwd: Path | None = None,
    timeout: int = 600,
    dry_run: bool = False,
    env: dict[str, str] | None = None,
) -> int:
    print(f"# step:{name}: {' '.join(cmd)}", flush=True)
    if dry_run:
        print(f"# dry-run: skip {name}", flush=True)
        return 0
    try:
        r = subprocess.run(
            cmd,
            cwd=str(cwd or REPO),
            env=env,
            timeout=timeout,
            check=False,
        )
        print(f"# step:{name}: exit={r.returncode}", flush=True)
        return int(r.returncode)
    except subprocess.TimeoutExpired:
        print(f"# step:{name}: TIMEOUT ({timeout}s)", file=sys.stderr, flush=True)
        return 124
    except Exception as e:
        print(f"# step:{name}: error {e}", file=sys.stderr, flush=True)
        return 1


def mac_line_running() -> bool:
    """Mac版LINE が起動中なら True（CHRLINE と競合）。"""
    try:
        r = subprocess.run(
            [
                "pgrep",
                "-f",
                r"application\.jp\.naver\.line\.mac|/Applications/LINE\.app",
            ],
            capture_output=True,
            check=False,
        )
        return r.returncode == 0
    except Exception:
        return False


def zaim_csv_needs_catchup(*, max_age_days: int = 2) -> bool:
    """毎日 12:00 の CSV を取りこぼした／失敗したとき True。"""
    if not ZAIM_WEEKLY_STATE.is_file():
        return True
    try:
        data = json.loads(ZAIM_WEEKLY_STATE.read_text(encoding="utf-8"))
    except Exception:
        return True
    if data.get("last_ok") is False:
        return True
    raw = str(data.get("last_success_at") or "").strip()
    if not raw:
        return True
    try:
        # 2026-08-01T23:48:04+0900
        ts = datetime.strptime(raw[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=JST)
    except ValueError:
        return True
    age = datetime.now(JST) - ts
    return age.total_seconds() >= max_age_days * 86400


def _parse_state_ts(raw: str) -> datetime | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=JST)
    except ValueError:
        return None


def this_week_sunday_slot() -> datetime:
    """今週日曜 08:00 JST（本線の予定時刻）。"""
    now = datetime.now(JST)
    days_since_sun = (now.weekday() + 1) % 7
    return now.replace(hour=8, minute=0, second=0, microsecond=0) - timedelta(
        days=days_since_sun
    )


def westudy_gdrive_needs_catchup() -> bool:
    """日曜 08:00 を取りこぼした／失敗したとき True。月曜以降の朝オープンで拾う。"""
    if os.environ.get("JARVIS_WESTUDY_GDRIVE_WEEKLY_DISABLE") == "1":
        return False
    try:
        r = subprocess.run(
            ["pgrep", "-f", "westudy_forum_all.py"],
            capture_output=True,
            check=False,
        )
        if r.returncode == 0:
            return False
    except Exception:
        pass
    now = datetime.now(JST)
    slot = this_week_sunday_slot()
    if now < slot:
        return False
    if not WESTUDY_GDRIVE_STATE.is_file():
        return True
    try:
        data = json.loads(WESTUDY_GDRIVE_STATE.read_text(encoding="utf-8"))
    except Exception:
        return True
    if data.get("last_ok") is False:
        return True
    ts = _parse_state_ts(str(data.get("last_success_at") or ""))
    if ts is None:
        return True
    return ts < slot


def spawn_westudy_gdrive_weekly(*, dry_run: bool) -> str:
    """Drive 添付週次をバックグラウンド起動（朝バンドルをブロックしない）。"""
    if not WESTUDY_GDRIVE_RUNNER.is_file():
        print(f"# westudy_gdrive: missing {WESTUDY_GDRIVE_RUNNER}", file=sys.stderr)
        return "missing"
    if dry_run:
        print("# dry-run: would spawn westudy_gdrive_archive_runner.sh", flush=True)
        return "dry_run"
    WESTUDY_GDRIVE_LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = open(WESTUDY_GDRIVE_LOG_DIR / "morning_catchup.out.log", "a", encoding="utf-8")
    err = open(WESTUDY_GDRIVE_LOG_DIR / "morning_catchup.err.log", "a", encoding="utf-8")
    try:
        out.write(f"\n# spawn {now_iso()}\n")
        out.flush()
        subprocess.Popen(
            ["/bin/zsh", str(WESTUDY_GDRIVE_RUNNER)],
            cwd=str(REPO),
            stdout=out,
            stderr=err,
            start_new_session=True,
            env=os.environ.copy(),
        )
        print("# westudy_gdrive: spawned weekly runner in background", flush=True)
        return "spawned"
    except Exception as e:
        print(f"# westudy_gdrive spawn failed: {e}", file=sys.stderr)
        out.close()
        err.close()
        return "error"


def portfolio_weekly_needs_catchup() -> bool:
    """今週のフル収集（ログインサイト）が未成功なら True。"""
    if os.environ.get("JARVIS_PORTFOLIO_WEEKLY_DISABLE") == "1":
        return False
    now = datetime.now(JST)
    y, w, _ = now.isocalendar()
    this_week = f"{y}-W{w:02d}"
    if not PORTFOLIO_WEEKLY_STATE.is_file():
        return True
    try:
        data = json.loads(PORTFOLIO_WEEKLY_STATE.read_text(encoding="utf-8"))
    except Exception:
        return True
    # 同一 ISO 週に実収集が成功していれば catchup 不要（2026-09-30）。
    # full_ok が立ちにくい常時エラー（例 bloomo）でも、毎朝フル実行しないため。
    if (
        data.get("iso_week") == this_week
        and int(data.get("ok") or 0) > 0
        and not data.get("hours_skip")
        and not data.get("cloud_only")
    ):
        return False
    if data.get("last_full_iso_week") != this_week:
        return True
    return data.get("last_full_ok") is not True


def spawn_portfolio_weekly(*, dry_run: bool) -> str:
    if not PORTFOLIO_WEEKLY_RUNNER.is_file():
        print(f"# portfolio_weekly: missing {PORTFOLIO_WEEKLY_RUNNER}", file=sys.stderr)
        return "missing"
    if dry_run:
        print("# dry-run: would spawn portfolio_weekly_runner.sh", flush=True)
        return "dry_run"
    PORTFOLIO_LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = open(PORTFOLIO_LOG_DIR / "morning_catchup.out.log", "a", encoding="utf-8")
    err = open(PORTFOLIO_LOG_DIR / "morning_catchup.err.log", "a", encoding="utf-8")
    try:
        out.write(f"\n# spawn {now_iso()}\n")
        out.flush()
        subprocess.Popen(
            ["/bin/zsh", str(PORTFOLIO_WEEKLY_RUNNER)],
            cwd=str(REPO),
            stdout=out,
            stderr=err,
            start_new_session=True,
            env=os.environ.copy(),
        )
        print("# portfolio_weekly: spawned weekly runner in background", flush=True)
        return "spawned"
    except Exception as e:
        print(f"# portfolio_weekly spawn failed: {e}", file=sys.stderr)
        out.close()
        err.close()
        return "error"


def _ym_add(ym: str, delta: int) -> str:
    y, m = map(int, ym.split("-"))
    m += delta
    while m > 12:
        m -= 12
        y += 1
    while m < 1:
        m += 12
        y -= 1
    return f"{y}-{m:02d}"


def etc_rebate_needs_catchup() -> bool:
    """毎月20〜26日窓で、前月利用分の還元が未反映なら True。"""
    if os.environ.get("JARVIS_ETC_REBATE_AUTO_DISABLE") == "1":
        return False
    if os.environ.get("JARVIS_ETC_MONTHLY_DISABLE") == "1":
        return False
    now = datetime.now(JST)
    if now.day < 20 or now.day > 26:
        return False
    target = _ym_add(now.strftime("%Y-%m"), -1)
    if not ETC_MONTHLY_STATE.is_file():
        return True
    try:
        data = json.loads(ETC_MONTHLY_STATE.read_text(encoding="utf-8"))
    except Exception:
        return True
    if data.get("disabled") is True:
        return False
    for h in data.get("rebate_history") or []:
        if (
            isinstance(h, dict)
            and h.get("target_month") == target
            and h.get("rebate_yen") is not None
        ):
            return False
    return True


def spawn_etc_rebate_monthly(*, dry_run: bool) -> str:
    if not ETC_REBATE_RUNNER.is_file():
        print(f"# etc_rebate: missing {ETC_REBATE_RUNNER}", file=sys.stderr)
        return "missing"
    if dry_run:
        print("# dry-run: would spawn etc_rebate_monthly_runner.sh", flush=True)
        return "dry_run"
    ETC_REBATE_LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = open(ETC_REBATE_LOG_DIR / "morning_catchup.out.log", "a", encoding="utf-8")
    err = open(ETC_REBATE_LOG_DIR / "morning_catchup.err.log", "a", encoding="utf-8")
    try:
        out.write(f"\n# spawn {now_iso()}\n")
        out.flush()
        subprocess.Popen(
            ["/bin/zsh", str(ETC_REBATE_RUNNER)],
            cwd=str(REPO),
            stdout=out,
            stderr=err,
            start_new_session=True,
            env=os.environ.copy(),
        )
        print("# etc_rebate: spawned monthly runner in background", flush=True)
        return "spawned"
    except Exception as e:
        print(f"# etc_rebate spawn failed: {e}", file=sys.stderr)
        out.close()
        err.close()
        return "error"


def vpoint_routine_needs_catchup() -> bool:
    """ウィンドウC（25〜月末）で当月未 stamp のとき。"""
    if os.environ.get("JARVIS_VPOINT_ROUTINE_DISABLE") == "1":
        return False
    if os.environ.get("JARVIS_VPOINT_MONTHLY_DISABLE") == "1":
        return False
    now = datetime.now(JST)
    if now.day < 25:
        return False
    if not VPOINT_MONTHLY_STATE.is_file():
        return True
    try:
        data = json.loads(VPOINT_MONTHLY_STATE.read_text(encoding="utf-8"))
    except Exception:
        return True
    if data.get("disabled") is True:
        return False
    return data.get("last_check_c") != now.strftime("%Y-%m")


def card_benefit_needs_catchup() -> bool:
    """年間特典ウォッチ: 28日以降で今月まだ成功印なし（停止 JARVIS_CARD_BENEFIT_DISABLE=1）。"""
    try:
        import jarvis_card_benefit_monthly as cbm

        return cbm.needs_catchup()
    except Exception as e:  # noqa: BLE001
        print(f"# card_benefit catchup check failed: {e}", file=sys.stderr)
        return False


def spawn_card_benefit_monthly(*, dry_run: bool) -> str:
    if not CARD_BENEFIT_RUNNER.is_file():
        print(f"# card_benefit: missing {CARD_BENEFIT_RUNNER}", file=sys.stderr)
        return "missing"
    if dry_run:
        print("# dry-run: would spawn card_benefit_monthly_runner.sh", flush=True)
        return "dry_run"
    CARD_BENEFIT_LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = open(CARD_BENEFIT_LOG_DIR / "morning_catchup.out.log", "a", encoding="utf-8")
    err = open(CARD_BENEFIT_LOG_DIR / "morning_catchup.err.log", "a", encoding="utf-8")
    try:
        out.write(f"\n# spawn {now_iso()}\n")
        out.flush()
        subprocess.Popen(
            ["/bin/zsh", str(CARD_BENEFIT_RUNNER)],
            cwd=str(REPO),
            stdout=out,
            stderr=err,
            start_new_session=True,
            env=os.environ.copy(),
        )
        print("# card_benefit: spawned runner in background", flush=True)
        return "spawned"
    except Exception as e:
        print(f"# card_benefit spawn failed: {e}", file=sys.stderr)
        out.close()
        err.close()
        return "error"


def teiki_draw_needs_catchup() -> bool:
    """テイチャン interval 到来、または抽選券残あり。"""
    if os.environ.get("JARVIS_TEIKI_BARAI_DISABLE") == "1":
        return False
    if not TEIKI_BARAI_STATE.is_file():
        return False
    try:
        teiki = json.loads(TEIKI_BARAI_STATE.read_text(encoding="utf-8"))
    except Exception:
        return False
    if teiki.get("disabled") is True:
        return False
    maintenance = teiki.get("site_status") == "maintenance"
    if not maintenance:
        # メンテ停止中の券数は前回値で古い。停止中は券数を理由に毎朝起動しない（D4）
        tickets = teiki.get("ticket_count")
        if isinstance(tickets, int) and tickets > 0:
            return True
        w = teiki.get("w_chance_tickets")
        if isinstance(w, int) and w > 0:
            return True
    last_s = str(teiki.get("last_check_at") or "")
    interval = int(
        (teiki.get("maintenance_interval_days") or 3)
        if maintenance
        else (teiki.get("interval_days") or 3)
    )
    if not last_s:
        return True
    try:
        last = datetime.fromisoformat(last_s.replace("Z", "+00:00"))
        if last.tzinfo is None:
            last = last.replace(tzinfo=JST)
    except ValueError:
        return True
    return datetime.now(JST) - last >= timedelta(days=interval)


def spawn_vpoint_routine(*, dry_run: bool) -> str:
    if not VPOINT_ROUTINE_RUNNER.is_file():
        print(f"# vpoint_routine: missing {VPOINT_ROUTINE_RUNNER}", file=sys.stderr)
        return "missing"
    if dry_run:
        print("# dry-run: would spawn vpoint_routine_runner.sh", flush=True)
        return "dry_run"
    VPOINT_ROUTINE_LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = open(VPOINT_ROUTINE_LOG_DIR / "morning_catchup.out.log", "a", encoding="utf-8")
    err = open(VPOINT_ROUTINE_LOG_DIR / "morning_catchup.err.log", "a", encoding="utf-8")
    try:
        out.write(f"\n# spawn {now_iso()}\n")
        out.flush()
        subprocess.Popen(
            ["/bin/zsh", str(VPOINT_ROUTINE_RUNNER)],
            cwd=str(REPO),
            stdout=out,
            stderr=err,
            start_new_session=True,
            env=os.environ.copy(),
        )
        print("# vpoint_routine: spawned runner in background", flush=True)
        return "spawned"
    except Exception as e:
        print(f"# vpoint_routine spawn failed: {e}", file=sys.stderr)
        out.close()
        err.close()
        return "error"


def spawn_teiki_draw(*, dry_run: bool) -> str:
    if not TEIKI_DRAW_RUNNER.is_file():
        print(f"# teiki_draw: missing {TEIKI_DRAW_RUNNER}", file=sys.stderr)
        return "missing"
    if dry_run:
        print("# dry-run: would spawn teiki_draw_runner.sh", flush=True)
        return "dry_run"
    TEIKI_DRAW_LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = open(TEIKI_DRAW_LOG_DIR / "morning_catchup.out.log", "a", encoding="utf-8")
    err = open(TEIKI_DRAW_LOG_DIR / "morning_catchup.err.log", "a", encoding="utf-8")
    try:
        out.write(f"\n# spawn {now_iso()}\n")
        out.flush()
        subprocess.Popen(
            ["/bin/zsh", str(TEIKI_DRAW_RUNNER)],
            cwd=str(REPO),
            stdout=out,
            stderr=err,
            start_new_session=True,
            env=os.environ.copy(),
        )
        print("# teiki_draw: spawned runner in background", flush=True)
        return "spawned"
    except Exception as e:
        print(f"# teiki_draw spawn failed: {e}", file=sys.stderr)
        out.close()
        err.close()
        return "error"


def this_week_family_journal_slot() -> datetime:
    """今週日曜 08:00 JST（金締 Journal 投影。WeStudy Drive と同刻）。"""
    now = datetime.now(JST)
    days_since_sun = (now.weekday() + 1) % 7
    return now.replace(hour=8, minute=0, second=0, microsecond=0) - timedelta(
        days=days_since_sun
    )


def partner_111_night_needs_catchup() -> bool:
    """20:30 JST 以降で今夜の 111 夜枠が未実施なら True。"""
    if (os.environ.get("JARVIS_PARTNER_111_NIGHT_DISABLE") or "").strip() in (
        "1",
        "true",
        "yes",
    ):
        return False
    now = datetime.now(JST)
    if (now.hour, now.minute) < (20, 30):
        return False
    today = today_jst()
    if not PARTNER_111_NIGHT_STATE.is_file():
        return True
    try:
        data = json.loads(PARTNER_111_NIGHT_STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True
    # 今夜すでに試行済み（失敗含む）なら回収しない（重複起動で QR・ダッシュボードが何度も出るため）
    return today not in (data.get("last_ok_date"), data.get("last_attempt_date"))


def spawn_partner_111_night(*, dry_run: bool) -> str:
    """夜枠 runner を裏起動（soft-fail）。"""
    if dry_run:
        print("# dry-run: would spawn partner_111_night", flush=True)
        return "dry-run"
    if not PARTNER_111_NIGHT_RUNNER.is_file():
        print("# partner_111_night: runner missing", file=sys.stderr, flush=True)
        return "missing"
    PARTNER_111_NIGHT_LOG.mkdir(parents=True, exist_ok=True)
    out = open(PARTNER_111_NIGHT_LOG / "morning_catchup.out.log", "a", encoding="utf-8")
    err = open(PARTNER_111_NIGHT_LOG / "morning_catchup.err.log", "a", encoding="utf-8")
    try:
        subprocess.Popen(
            ["/bin/zsh", str(PARTNER_111_NIGHT_RUNNER)],
            cwd=str(REPO),
            stdout=out,
            stderr=err,
            start_new_session=True,
            env=os.environ.copy(),
        )
        print("# partner_111_night: spawned (20:30窓取りこぼし)", flush=True)
        return "spawned"
    except OSError as e:
        print(f"# partner_111_night spawn failed: {e}", file=sys.stderr, flush=True)
        out.close()
        err.close()
        return "fail"


def family_journal_weekly_needs_catchup() -> bool:
    """日曜 08:00 枠が未成功なら True（月曜以降の朝オープンで拾う）。"""
    if os.environ.get("JARVIS_FAMILY_JOURNAL_WEEKLY_DISABLE") == "1":
        return False
    now = datetime.now(JST)
    slot = this_week_family_journal_slot()
    if now < slot:
        return False
    if not FAMILY_JOURNAL_STATE.is_file():
        return True
    try:
        data = json.loads(FAMILY_JOURNAL_STATE.read_text(encoding="utf-8"))
    except Exception:
        return True
    if data.get("disabled") is True:
        return False
    if data.get("last_ok") is False:
        return True
    if not data.get("page_id"):
        return True
    # 金締ラベルが直近金曜と一致し、かつ slot 以降成功
    fri = now.replace(hour=0, minute=0, second=0, microsecond=0)
    fri = fri - timedelta(days=(fri.weekday() - 4) % 7)
    expect_week = f"金締-{fri.strftime('%Y-%m-%d')}"
    if str(data.get("week") or "") != expect_week:
        return True
    ts = _parse_state_ts(str(data.get("last_success_at") or ""))
    if ts is None:
        return True
    return ts < slot


def spawn_family_journal_weekly(*, dry_run: bool) -> str:
    if not FAMILY_JOURNAL_RUNNER.is_file():
        print(f"# family_journal: missing {FAMILY_JOURNAL_RUNNER}", file=sys.stderr)
        return "missing"
    if dry_run:
        print("# dry-run: would spawn family_journal_weekly_runner.sh", flush=True)
        return "dry_run"
    FAMILY_JOURNAL_LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = open(FAMILY_JOURNAL_LOG_DIR / "morning_catchup.out.log", "a", encoding="utf-8")
    err = open(FAMILY_JOURNAL_LOG_DIR / "morning_catchup.err.log", "a", encoding="utf-8")
    try:
        out.write(f"\n# spawn {now_iso()}\n")
        out.flush()
        subprocess.Popen(
            ["/bin/zsh", str(FAMILY_JOURNAL_RUNNER)],
            cwd=str(REPO),
            stdout=out,
            stderr=err,
            start_new_session=True,
            env=os.environ.copy(),
        )
        print("# family_journal: spawned weekly runner in background", flush=True)
        return "spawned"
    except Exception as e:
        print(f"# family_journal spawn failed: {e}", file=sys.stderr)
        out.close()
        err.close()
        return "error"


def spawn_zaim_csv_weekly(*, dry_run: bool) -> str:
    """週次 CSV をバックグラウンド起動（朝バンドルをブロックしない）。"""
    if not ZAIM_WEEKLY_RUNNER.is_file():
        print(f"# zaim_csv: missing {ZAIM_WEEKLY_RUNNER}", file=sys.stderr)
        return "missing"
    if dry_run:
        print("# dry-run: would spawn zaim_csv_weekly_runner.sh", flush=True)
        return "dry_run"
    ZAIM_LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = open(ZAIM_LOG_DIR / "morning_catchup.out.log", "a", encoding="utf-8")
    err = open(ZAIM_LOG_DIR / "morning_catchup.err.log", "a", encoding="utf-8")
    try:
        out.write(f"\n# spawn {now_iso()}\n")
        out.flush()
        subprocess.Popen(
            ["/bin/zsh", str(ZAIM_WEEKLY_RUNNER)],
            cwd=str(REPO),
            stdout=out,
            stderr=err,
            start_new_session=True,
            env=os.environ.copy(),
        )
        print("# zaim_csv: spawned weekly runner in background", flush=True)
        return "spawned"
    except Exception as e:
        print(f"# zaim_csv spawn failed: {e}", file=sys.stderr)
        out.close()
        err.close()
        return "error"


def upsert_sync_meta(results: dict[str, Any]) -> None:
    """mac_morning_refreshed_at 等を sync_meta へ。"""
    try:
        from supabase import create_client
    except ImportError:
        print("# sync_meta: supabase package missing", file=sys.stderr)
        return
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("# sync_meta: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return
    ts = now_iso()
    rows = [
        {"key": "mac_morning_refreshed_at", "value": ts, "updated_at": ts},
        {
            "key": "mac_morning_refresh_ok",
            "value": "1" if results.get("ok") else "0",
            "updated_at": ts,
        },
        {
            "key": "mac_morning_refresh_summary",
            "value": json.dumps(results, ensure_ascii=False)[:1800],
            "updated_at": ts,
        },
    ]
    try:
        sb = create_client(url, key)
        sb.table("sync_meta").upsert(rows, on_conflict="key").execute()
        print(f"# sync_meta: mac_morning_refreshed_at={ts}", flush=True)
    except Exception as e:
        print(f"# sync_meta upsert failed: {e}", file=sys.stderr)


def partner_base() -> Path:
    raw = (os.environ.get("YORITOORI_BASE_PATH") or "").strip()
    if raw:
        return Path(raw).expanduser()
    return (
        Path.home()
        / "Library"
        / "CloudStorage"
        / "OneDrive-個人用"
        / "215_神・大家さん倶楽部"
        / "C2_ルーティン作業"
        / "26_パートナー社への相談"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Morning Mac-required refresh bundle")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="同一日の再実行抑制を無視")
    ap.add_argument(
        "--with-line",
        action="store_true",
        help="CHRLINE／オプチャ同期を含める（重い・認証注意）",
    )
    ap.add_argument(
        "--skip-fetch",
        action="store_true",
        help="gmail_to_yoritoori をスキップ",
    )
    ap.add_argument(
        "--skip-push",
        action="store_true",
        help="dashboard_push をスキップ",
    )
    args = ap.parse_args()

    with_line = args.with_line or (
        (os.environ.get("JARVIS_MORNING_WITH_LINE") or "").strip() in ("1", "true", "yes")
    )

    LOG_DIR.mkdir(parents=True, exist_ok=True)

    if not args.dry_run and not acquire_run_lock():
        print(f"# skip: another morning_mac_refresh is running ({RUN_LOCK_PATH})", flush=True)
        return 0

    # 朝バンドル済でも、20:30以降に未実施の 111 夜枠だけ回収（Mac 再開）
    if (
        not args.force
        and already_refreshed_today()
        and partner_111_night_needs_catchup()
    ):
        print(
            f"# morning refresh already done; partner_111_night catchup only "
            f"({today_jst()})",
            flush=True,
        )
        spawn_partner_111_night(dry_run=args.dry_run)
        return 0

    if not args.force and already_refreshed_today():
        print(f"# skip: already refreshed today ({today_jst()})")
        return 0

    hour = datetime.now(JST).hour
    if not args.force and not (5 <= hour <= 22):
        print(f"# skip: outside daytime window (hour={hour})")
        return 0

    print(f"# morning_mac_refresh start {now_iso()} with_line={with_line}")
    results: dict[str, Any] = {
        "started_at": now_iso(),
        "with_line": with_line,
        "steps": {},
    }
    exe = py_exe()
    failures = 0

    # 1. Web 送信済み → やり取り追記
    rc = run_step(
        "catchup",
        [exe, str(CATCHUP)],
        timeout=180,
        dry_run=args.dry_run,
    )
    results["steps"]["catchup"] = rc
    if rc != 0:
        failures += 1

    # 1b. トリアージ閉じた件の Gmail 既読＋物件紹介 pending 除外
    if GMAIL_READ_CATCHUP.is_file():
        rc = run_step(
            "triage_gmail_read",
            [exe, str(GMAIL_READ_CATCHUP), "--cleanup-re-pending", "--rescue-partner"],
            timeout=300,
            dry_run=args.dry_run,
        )
        results["steps"]["triage_gmail_read"] = rc
        if rc != 0:
            failures += 1
    else:
        results["steps"]["triage_gmail_read"] = "skipped"

    # 1c. Gmail token ヘルス（soft-fail・スコープ欠落の早期検知）
    if GMAIL_TOKEN_HEALTH.is_file():
        if os.environ.get("JARVIS_GMAIL_TOKEN_HEALTH_DISABLE", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        ):
            results["steps"]["gmail_token_health"] = "skipped"
        else:
            rc = run_step(
                "gmail_token_health",
                [exe, str(GMAIL_TOKEN_HEALTH), "--mark-prompted"],
                timeout=60,
                dry_run=args.dry_run,
            )
            results["steps"]["gmail_token_health"] = rc
            if rc != 0:
                print(f"# gmail_token_health soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["gmail_token_health"] = "skipped"

    # 1d. ループウェアの見張りファイル（入口ごとの記録・今週の学び・判断待ち。soft-fail）
    if LOOPWARE_STATUS.is_file():
        rc = run_step("loopware_status", [exe, str(LOOPWARE_STATUS)], timeout=90, dry_run=args.dry_run)
        results["steps"]["loopware_status"] = rc
        if rc != 0:
            print(f"# loopware_status attention rc={rc}", file=sys.stderr)
    else:
        results["steps"]["loopware_status"] = "skipped"

    # 2. パートナー Gmail → OneDrive（軽量=通常差分）
    if not args.skip_fetch:
        if GMAIL_SCRIPT.is_file():
            env = os.environ.copy()
            env.setdefault("YORITOORI_BASE_PATH", str(partner_base()))
            rc = run_step(
                "gmail_fetch",
                [exe, str(GMAIL_SCRIPT)],
                cwd=MANUAL_DIR,
                timeout=900,
                dry_run=args.dry_run,
                env=env,
            )
            results["steps"]["gmail_fetch"] = rc
            if rc != 0:
                failures += 1
        else:
            print(f"# gmail_fetch: missing {GMAIL_SCRIPT}", file=sys.stderr)
            results["steps"]["gmail_fetch"] = -1
            failures += 1
    else:
        results["steps"]["gmail_fetch"] = "skipped"

    # 2c. Grok [Grok調査] → KURASHIFT deals（軽量・失敗しても朝バンドルは続行）
    if KURASHIFT_GROK_MATCH.is_file() and not args.skip_fetch:
        rc = run_step(
            "kurashift_grok_mail",
            [exe, str(KURASHIFT_GROK_MATCH), "--grok-only", "--apply"],
            timeout=180,
            dry_run=args.dry_run,
        )
        results["steps"]["kurashift_grok_mail"] = rc
        if rc != 0:
            print(f"# kurashift_grok_mail soft-fail rc={rc}", file=sys.stderr)
        # 証憑（Grok調査添付 → Drive/OneDrive フォルダ）soft-fail
        if KURASHIFT_S1_EVIDENCE.is_file():
            rc_ev = run_step(
                "kurashift_s1_evidence",
                [exe, str(KURASHIFT_S1_EVIDENCE), "--poll-recent"],
                timeout=180,
                dry_run=args.dry_run,
            )
            results["steps"]["kurashift_s1_evidence"] = rc_ev
            if rc_ev != 0:
                print(
                    f"# kurashift_s1_evidence soft-fail rc={rc_ev}",
                    file=sys.stderr,
                )
        else:
            results["steps"]["kurashift_s1_evidence"] = "skipped"
        # 2c0b. 物件進行ゲート 114（Jarvis 不要・soft-fail。上限時もプログラムで Bカードまで）
        if PROPERTY_GATE_DEGRADED.is_file() and (
            os.environ.get("JARVIS_PROPERTY_GATE_DISABLE") or ""
        ).strip() != "1":
            gate_cmd = [exe, str(PROPERTY_GATE_DEGRADED)]
            if args.dry_run:
                gate_cmd.append("--dry-run")
            rc_gate = run_step(
                "property_gate_114",
                gate_cmd,
                timeout=180,
                dry_run=False,
            )
            results["steps"]["property_gate_114"] = rc_gate
            if rc_gate != 0:
                print(
                    f"# property_gate_114 soft-fail rc={rc_gate}",
                    file=sys.stderr,
                )
        else:
            results["steps"]["property_gate_114"] = "skipped"
    else:
        results["steps"]["kurashift_grok_mail"] = "skipped"

    # 2c1. Grok 部長日報 → 業者リスト mark / 探索 YAML（soft-fail）
    if GROK_BUCHO_APPLY.is_file() and not args.skip_fetch:
        rc = run_step(
            "grok_bucho_mail_apply",
            [exe, str(GROK_BUCHO_APPLY), "--apply"],
            timeout=120,
            dry_run=args.dry_run,
        )
        results["steps"]["grok_bucho_mail_apply"] = rc
        if rc != 0:
            print(f"# grok_bucho_mail_apply soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["grok_bucho_mail_apply"] = "skipped"

    # 2c1-inbox. 部長ボックス Drive poll（soft-fail · push は朝の dashboard に任せる）
    if BUCHO_INBOX_POLL.is_file() and not args.skip_fetch:
        rc = run_step(
            "bucho_inbox_poll",
            [exe, str(BUCHO_INBOX_POLL)],
            timeout=60,
            dry_run=args.dry_run,
        )
        results["steps"]["bucho_inbox_poll"] = rc
        if rc != 0:
            print(f"# bucho_inbox_poll soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["bucho_inbox_poll"] = "skipped"

    # 2c1-todoist-comment. jarvis@ 未読 Todoist 通知＋API保険（soft-fail・既読化しない）
    if TODOIST_COMMENT_INBOX.is_file() and not args.skip_fetch:
        rc = run_step(
            "todoist_comment_inbox",
            [exe, str(TODOIST_COMMENT_INBOX)],
            timeout=90,
            dry_run=args.dry_run,
        )
        results["steps"]["todoist_comment_inbox"] = rc
        if rc != 0:
            print(f"# todoist_comment_inbox soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["todoist_comment_inbox"] = "skipped"

    # 2c1-todoist-hold-stamp. UI で HOLD へ移したタスクの since 印穴埋め（soft-fail）
    if TODOIST_API.is_file() and not args.skip_fetch:
        if os.environ.get("JARVIS_TODOIST_HOLD_STAMP_DISABLE", "").strip() in (
            "1",
            "true",
            "yes",
        ):
            results["steps"]["todoist_hold_stamp"] = "skipped"
        else:
            rc = run_step(
                "todoist_hold_stamp",
                [exe, str(TODOIST_API), "hold-stamp-missing"],
                timeout=120,
                dry_run=args.dry_run,
            )
            results["steps"]["todoist_hold_stamp"] = rc
            if rc != 0:
                print(f"# todoist_hold_stamp soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["todoist_hold_stamp"] = "skipped"

    # 2c1-inbox-glucon. グルコン材料 Drive → Supabase（soft-fail）
    if GLUCON_MATERIALS_IMPORT.is_file() and not args.skip_fetch:
        rc = run_step(
            "glucon_materials_import",
            [exe, str(GLUCON_MATERIALS_IMPORT), "--apply"],
            timeout=120,
            dry_run=args.dry_run,
        )
        results["steps"]["glucon_materials_import"] = rc
        if rc != 0:
            print(f"# glucon_materials_import soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["glucon_materials_import"] = "skipped"

    # 2c1-inbox-fee. 日曜朝: 年会費・引落要約 → resource outbox（ホーク週次前 · soft-fail）
    if (
        datetime.now(JST).weekday() == 6
        and CARD_FEE_RESOURCE_OUTBOX.is_file()
        and not args.skip_fetch
    ):
        rc = run_step(
            "card_fee_resource_outbox",
            [exe, str(CARD_FEE_RESOURCE_OUTBOX), "--apply"],
            timeout=60,
            dry_run=args.dry_run,
        )
        results["steps"]["card_fee_resource_outbox"] = rc
        if rc != 0:
            print(f"# card_fee_resource_outbox soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["card_fee_resource_outbox"] = "skipped"

    # 2c1b. 朝の天気＋カレンダー → JarvisBox weather（soft-fail）
    if WEATHER_MORNING_BRIEF.is_file() and not args.skip_fetch:
        rc = run_step(
            "weather_morning_brief",
            [exe, str(WEATHER_MORNING_BRIEF)],
            timeout=90,
            dry_run=args.dry_run,
        )
        results["steps"]["weather_morning_brief"] = rc
        if rc != 0:
            print(f"# weather_morning_brief soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["weather_morning_brief"] = "skipped"

    # 2c1a. Grok [Grok修繕候補] → 修繕 YAML / sync（soft-fail）
    if GROK_REPAIR_APPLY.is_file() and not args.skip_fetch:
        rc = run_step(
            "grok_repair_mail_apply",
            [exe, str(GROK_REPAIR_APPLY), "--apply"],
            timeout=180,
            dry_run=args.dry_run,
        )
        results["steps"]["grok_repair_mail_apply"] = rc
        if rc != 0:
            print(f"# grok_repair_mail_apply soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["grok_repair_mail_apply"] = "skipped"

    # 2c1a2. 管理会社・事前確認返信候補（soft-fail · dry提案中心）
    if MGMT_REPLY_APPLY.is_file() and not args.skip_fetch:
        rc = run_step(
            "mgmt_precheck_reply",
            [exe, str(MGMT_REPLY_APPLY), "--days", "7", "--dry-run"],
            timeout=180,
            dry_run=args.dry_run,
        )
        results["steps"]["mgmt_precheck_reply"] = rc
        if rc != 0:
            print(f"# mgmt_precheck_reply soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["mgmt_precheck_reply"] = "skipped"

    # 2c1a3. S2 業者開拓 stall（キュー補給・sync_meta・必要時 #ops · soft-fail）
    # vendor_sync は runner 内でも走るが、従来どおり単独 sync も維持
    if VENDOR_OUTREACH_STALL.is_file() and not args.skip_fetch:
        if os.environ.get("JARVIS_VENDOR_OUTREACH_STALL_DISABLE", "").strip() in (
            "1",
            "true",
            "yes",
        ):
            results["steps"]["vendor_outreach_stall"] = "skipped"
        else:
            rc = run_step(
                "vendor_outreach_stall",
                [exe, str(VENDOR_OUTREACH_STALL), "--apply", "--lane", "all"],
                timeout=300,
                dry_run=args.dry_run,
            )
            results["steps"]["vendor_outreach_stall"] = rc
            if rc != 0:
                print(f"# vendor_outreach_stall soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["vendor_outreach_stall"] = "skipped"

    # 2c1b. 業者リスト → Supabase 投影（soft-fail）
    if KURASHIFT_VENDOR_SYNC.is_file() and not args.skip_fetch:
        rc = run_step(
            "kurashift_vendor_sync",
            [exe, str(KURASHIFT_VENDOR_SYNC), "--apply"],
            timeout=180,
            dry_run=args.dry_run,
        )
        results["steps"]["kurashift_vendor_sync"] = rc
        if rc != 0:
            print(f"# kurashift_vendor_sync soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["kurashift_vendor_sync"] = "skipped"

    # 2c1c. 第一問合せ返信取込（soft-fail）
    if KURASHIFT_INQUIRY_POLL.is_file() and not args.skip_fetch:
        rc = run_step(
            "kurashift_inquiry_poll",
            [exe, str(KURASHIFT_INQUIRY_POLL), "--poll-replies"],
            timeout=300,
            dry_run=args.dry_run,
        )
        results["steps"]["kurashift_inquiry_poll"] = rc
        if rc != 0:
            print(f"# kurashift_inquiry_poll soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["kurashift_inquiry_poll"] = "skipped"

    # 2c2. 地場業者返信 → Jarvis Dashboard general（estate・下書き付き）
    if VENDOR_REPLY_TRIAGE.is_file() and not args.skip_fetch:
        rc = run_step(
            "vendor_reply_triage",
            [
                exe,
                str(VENDOR_REPLY_TRIAGE),
                "--push",
                "--mark-inbound-replied",
                "--slack",
            ],
            timeout=180,
            dry_run=args.dry_run,
        )
        results["steps"]["vendor_reply_triage"] = rc
        if rc != 0:
            print(f"# vendor_reply_triage soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["vendor_reply_triage"] = "skipped"

    # 2c2b. メール要対応 → Slack #consult（返信／見送り／Todoist）
    if MAIL_ACTION_SLACK.is_file() and not args.skip_fetch:
        rc = run_step(
            "mail_action_slack",
            [exe, str(MAIL_ACTION_SLACK), "--from-triage", "--limit", "5", "--morning"],
            timeout=300,  # 子のロック待ち（120秒）＋投稿の時間
            dry_run=args.dry_run,
        )
        results["steps"]["mail_action_slack"] = rc
        if rc != 0:
            print(f"# mail_action_slack soft-fail rc={rc}", file=sys.stderr)
        # T5: 見送り学習／pending 健全性（#ops は異常時のみ）
        mute_cli = REPO / "scripts" / "jarvis_mail_action_mute.py"
        if mute_cli.is_file():
            rc_h = run_step(
                "mail_action_health",
                [exe, str(mute_cli), "--health", "--notify-ops"],
                timeout=60,
                dry_run=args.dry_run,
            )
            results["steps"]["mail_action_health"] = rc_h
            if rc_h not in (0, "skipped"):
                print(f"# mail_action_health soft-fail rc={rc_h}", file=sys.stderr)
    else:
        results["steps"]["mail_action_slack"] = "skipped"

    # 2c2b-2. 購入の返信の突き合わせ（アイテム740）。使っている時だけ。合わない時だけ #ops
    if (os.environ.get("SLACK_CHANNEL_PURCHASE") or "").strip() and not args.skip_fetch:
        rc = run_step(
            "purchase_reconcile",
            [exe, str(REPO / "scripts" / "jarvis_purchase_route.py"), "reconcile", "--notify"],
            timeout=120,
            dry_run=args.dry_run,
        )
        results["steps"]["purchase_reconcile"] = rc
        if rc not in (0, "skipped"):
            print(f"# purchase_reconcile soft-fail rc={rc}", file=sys.stderr)

    # 2c2c. 報告スレ FB 拾い（Phase 1 · soft-fail · Bot token 必要）
    if SLACK_REPORT_FB_POLL.is_file() and not args.skip_fetch:
        rc = run_step(
            "slack_report_fb_poll",
            [exe, str(SLACK_REPORT_FB_POLL), "--apply"],
            timeout=120,
            dry_run=args.dry_run,
        )
        results["steps"]["slack_report_fb_poll"] = rc
        if rc != 0:
            print(f"# slack_report_fb_poll soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["slack_report_fb_poll"] = "skipped"

    # 2c2d. 317 コメント起動（FB＋Todoist Webhook・soft-fail。専用 launchd 本線）
    if COMMENT_DISPATCH.is_file() and not args.skip_fetch:
        if os.environ.get("JARVIS_COMMENT_DISPATCH_DISABLE", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        ):
            results["steps"]["comment_dispatch_317"] = "skipped"
        else:
            rc = run_step(
                "comment_dispatch_317",
                [exe, str(COMMENT_DISPATCH), "--apply"],
                timeout=180,
                dry_run=args.dry_run,
            )
            results["steps"]["comment_dispatch_317"] = rc
            if rc != 0:
                print(f"# comment_dispatch_317 soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["comment_dispatch_317"] = "skipped"

    if VENDOR_CATCHUP.is_file():
        rc = run_step(
            "vendor_catchup",
            [exe, str(VENDOR_CATCHUP)],
            timeout=60,
            dry_run=args.dry_run,
        )
        results["steps"]["vendor_catchup"] = rc
    else:
        results["steps"]["vendor_catchup"] = "skipped"

    # 2c3. KURASHIFT 不動産日次ダイジェスト（stdout のみ・soft-fail）
    if KURASHIFT_RE_DAILY_DIGEST.is_file() and not args.skip_fetch:
        rc = run_step(
            "kurashift_re_daily_digest",
            [exe, str(KURASHIFT_RE_DAILY_DIGEST)],
            timeout=60,
            dry_run=args.dry_run,
        )
        results["steps"]["kurashift_re_daily_digest"] = rc
        if rc != 0:
            print(f"# kurashift_re_daily_digest soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["kurashift_re_daily_digest"] = "skipped"

    # 2c3b. AIエージェントチーム Slack 日次集約（#report・1日1通・soft-fail）
    if AGENT_TEAM_DAILY_DIGEST.is_file() and not args.skip_fetch:
        digest_args = [exe, str(AGENT_TEAM_DAILY_DIGEST)]
        if args.dry_run:
            digest_args.append("--dry-run")
        else:
            digest_args.append("--post")
        rc = run_step(
            "agent_team_daily_digest",
            digest_args,
            timeout=90,
            dry_run=False,  # 上で --dry-run/--post を付けたので二重にしない
        )
        results["steps"]["agent_team_daily_digest"] = rc
        if rc != 0:
            print(f"# agent_team_daily_digest soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["agent_team_daily_digest"] = "skipped"

    # 2c4. KURASHIFT 候補自動クリーンアップ（低スコア・エリア外・放置物件の自然退避）
    if KURASHIFT_RE_CLEANUP.is_file() and not args.skip_fetch:
        rc = run_step(
            "kurashift_re_cleanup",
            [exe, str(KURASHIFT_RE_CLEANUP), "--apply"],
            timeout=120,
            dry_run=args.dry_run,
        )
        results["steps"]["kurashift_re_cleanup"] = rc
        if rc != 0:
            print(f"# kurashift_re_cleanup soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["kurashift_re_cleanup"] = "skipped"

    # 2c5. KURASHIFT Obsidian S3/ペルソナ調査結果を kurashift_re_deals へ自動同期
    if KURASHIFT_OBSIDIAN_PICK_SYNC.is_file() and not args.skip_fetch:
        rc = run_step(
            "kurashift_obsidian_pick_sync",
            [exe, str(KURASHIFT_OBSIDIAN_PICK_SYNC), "--apply"],
            timeout=120,
            dry_run=args.dry_run,
        )
        results["steps"]["kurashift_obsidian_pick_sync"] = rc
        if rc != 0:
            print(f"# kurashift_obsidian_pick_sync soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["kurashift_obsidian_pick_sync"] = "skipped"

    # 2a. 取込後の新規未返信を partner レーンへ（夜バッチ待ちだとダッシュに出ない）
    night_triage = REPO / "scripts" / "jarvis_night_triage.py"
    if night_triage.is_file():
        rc = run_step(
            "partner_triage_catchup",
            [exe, str(night_triage), "--skip-fetch", "--lane", "partner"],
            timeout=900,
            dry_run=args.dry_run,
        )
        results["steps"]["partner_triage_catchup"] = rc
        if rc != 0:
            print(f"# partner_triage_catchup soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["partner_triage_catchup"] = "skipped"

    # 2b. Journal／チャット関心 → 要確認アップデート（朝1回・常時監視なし）
    if INTENT_SYNC.is_file():
        rc = run_step(
            "intent_sync",
            [exe, str(INTENT_SYNC), "--pull-journal", "--push"],
            timeout=300,
            dry_run=args.dry_run,
        )
        results["steps"]["intent_sync"] = rc
        # 失敗しても朝バンドル全体は落とさない（負荷・JWT ずれ等）
        if rc != 0:
            print(f"# intent_sync soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["intent_sync"] = "skipped"

    # 2b2. 空手アドバイザー Grok Bot 自律リサーチ同期（Obsidian & OGD反映）
    if KARATE_ADVISOR_SYNC.is_file():
        rc = run_step(
            "karate_advisor_sync",
            [exe, str(KARATE_ADVISOR_SYNC)],
            timeout=120,
            dry_run=args.dry_run,
        )
        results["steps"]["karate_advisor_sync"] = rc
        if rc != 0:
            print(f"# karate_advisor_sync soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["karate_advisor_sync"] = "skipped"

    # 2b3. 議事録整理 714（提案のみ・soft-fail。Notion 作成は人了承後）
    if MEETING_MINUTES_CURATE.is_file() and not os.environ.get(
        "JARVIS_MEETING_MINUTES_CURATE_DISABLE", ""
    ).strip() in ("1", "true", "yes"):
        rc = run_step(
            "meeting_minutes_curate",
            [exe, str(MEETING_MINUTES_CURATE), "scan", "--mark-prompted"],
            timeout=180,
            dry_run=args.dry_run,
        )
        results["steps"]["meeting_minutes_curate"] = rc
        if rc != 0:
            print(f"# meeting_minutes_curate soft-fail rc={rc}", file=sys.stderr)
    else:
        results["steps"]["meeting_minutes_curate"] = "skipped"

    # 714 saved-only outbox recovery is independent of new-meeting scan success.
    if MEETING_MINUTES_CURATE.is_file():
        results["steps"]["meeting_todo_recover"] = run_step(
            "meeting_todo_recover", [exe,str(MEETING_MINUTES_CURATE),"recover"],
            timeout=180,dry_run=args.dry_run)

    # 3–4. 状況ウォッチ再集約込みの投影 push（push 内で situation_watch 実行）
    if not args.skip_push:
        rc = run_step(
            "dashboard_push",
            [exe, str(PUSH)],
            timeout=600,
            dry_run=args.dry_run,
        )
        results["steps"]["dashboard_push"] = rc
        if rc != 0:
            failures += 1
    else:
        results["steps"]["dashboard_push"] = "skipped"

    # 4b. Ops Fail ローカル修復キュー（Cloud 上限時の受け皿）
    ops_worker = REPO / "scripts" / "jarvis_ops_fail_local_worker.py"
    if ops_worker.is_file():
        rc = run_step(
            "ops_fail_local",
            [exe, str(ops_worker)],
            timeout=1200,
            dry_run=args.dry_run,
        )
        results["steps"]["ops_fail_local"] = rc
        if rc != 0:
            failures += 1
    else:
        results["steps"]["ops_fail_local"] = "skipped"

    # 5. 任意: CHRLINE／オプチャ
    if with_line:
        if mac_line_running():
            print(
                "# line: Mac版LINE 起動中のためスキップ（トークン保護）",
                file=sys.stderr,
            )
            results["steps"]["line"] = "skipped_mac_line"
        elif RUN_PATCH.is_file():
            rc = run_step(
                "line",
                [
                    str(RUN_PATCH),
                    "chrline_yoritoori_inbox_fetch.py",
                    "--allow-qr-login",
                    "--discover-thread-mids-dry-run",
                ],
                cwd=POC,
                timeout=1800,
                dry_run=args.dry_run,
            )
            results["steps"]["line"] = rc
            if rc != 0:
                failures += 1
            # LINE 後にもう一度投影を揃える
            if not args.skip_push and not args.dry_run and rc == 0:
                rc2 = run_step(
                    "dashboard_push_after_line",
                    [exe, str(PUSH), "--triage-only"],
                    timeout=300,
                    dry_run=False,
                )
                results["steps"]["dashboard_push_after_line"] = rc2
        else:
            print(f"# line: missing {RUN_PATCH}", file=sys.stderr)
            results["steps"]["line"] = -1
            failures += 1
    else:
        results["steps"]["line"] = "skipped"

    # 6. Zaim CSV の取りこぼし（毎日 12:00 失敗／Mac スリープ時のフォールバック）
    if zaim_csv_needs_catchup():
        results["steps"]["zaim_csv_weekly"] = spawn_zaim_csv_weekly(dry_run=args.dry_run)
    else:
        results["steps"]["zaim_csv_weekly"] = "fresh"
        print("# zaim_csv: skip (success within 2 days)", flush=True)

    # 6b. /zaim「今すぐ更新」キュー＋軽量 bank_sync_check
    try:
        refresh_py = REPO / "scripts" / "jarvis_zaim_refresh_queue_poll.py"
        check_py = REPO / "scripts" / "jarvis_zaim_bank_sync_check.py"
        if refresh_py.is_file():
            if args.dry_run:
                print("# dry-run: zaim_refresh_queue_poll --apply", flush=True)
                results["steps"]["zaim_refresh_queue"] = "dry-run"
            else:
                rc_q = subprocess.call(
                    [exe, str(refresh_py), "--apply"],
                    cwd=str(REPO),
                    timeout=600,
                )
                results["steps"]["zaim_refresh_queue"] = rc_q
                print(f"# zaim_refresh_queue: rc={rc_q}", flush=True)
        if check_py.is_file() and not args.dry_run:
            rc_b = subprocess.call(
                [exe, str(check_py)],
                cwd=str(REPO),
                timeout=180,
            )
            results["steps"]["zaim_bank_sync_check"] = rc_b
            print(f"# zaim_bank_sync_check: rc={rc_b}", flush=True)
            kpi_py = REPO / "scripts" / "jarvis_zaim_link_kpi.py"
            if kpi_py.is_file():
                rc_k = subprocess.call([exe, str(kpi_py), "--push"], cwd=str(REPO), timeout=120)
                results["steps"]["zaim_link_kpi"] = rc_k
            # KPI タブ: LINE 本文取得率・大きなプロジェクトの進捗（Orca アイテム）を写す（読むだけ）
            mac_kpi_py = REPO / "scripts" / "jarvis_kpi_mac_push.py"
            if mac_kpi_py.is_file():
                rc_m = subprocess.call([exe, str(mac_kpi_py), "--push"], cwd=str(REPO), timeout=180,
                                       stdout=subprocess.DEVNULL)
                results["steps"]["kpi_mac_push"] = rc_m
            # KPI タブ「判断の量」（アイテム580）: Orca の問い・答え・待ち・おすすめ通りの率を日ごとに写す（読むだけ）
            dv_py = REPO / "scripts" / "jarvis_kpi_decision_volume.py"
            if dv_py.is_file():
                rc_dv = subprocess.call([exe, str(dv_py), "--push"], cwd=str(REPO), timeout=300,
                                        stdout=subprocess.DEVNULL)
                results["steps"]["kpi_decision_volume"] = rc_dv
            # KPI タブ「Todoist の件数」（アイテム591）: 残り・新規・処置・期日切れを日ごとに写す（読むだけ）
            td_py = REPO / "scripts" / "jarvis_kpi_todoist_daily.py"
            if td_py.is_file():
                rc_td = subprocess.call([exe, str(td_py), "--push"], cwd=str(REPO), timeout=240,
                                        stdout=subprocess.DEVNULL)
                results["steps"]["kpi_todoist_daily"] = rc_td
            # KPI タブ「通勤ブリーフ」（アイテム589）: Slack のブリーフとまとめから、載せた・話した件数を数える（読むだけ・投稿しない）
            cb_py = REPO / "scripts" / "jarvis_kpi_commute_brief.py"
            if cb_py.is_file():
                rc_cb = subprocess.call([exe, str(cb_py), "--push"], cwd=str(REPO), timeout=180,
                                        stdout=subprocess.DEVNULL)
                results["steps"]["kpi_commute_brief"] = rc_cb
            # KPI タブ「人に渡せる作り」（アイテム455）: 毎日数えて写す。月曜は週の報告（悪化した時だけ Slack）
            port_py = REPO / "scripts" / "jarvis_portability_scan.py"
            if port_py.is_file():
                port_cmd = [exe, str(port_py), "--push"] + (["--weekly"] if datetime.now().weekday() == 0 else [])
                rc_p = subprocess.call(port_cmd, cwd=str(REPO), timeout=240, stdout=subprocess.DEVNULL)
                results["steps"]["portability_kpi"] = rc_p
    except Exception as e:
        print(f"# zaim morning extras failed: {e}", file=sys.stderr)
        results["steps"]["zaim_refresh_queue"] = -1

    # 6c. KPI ボード「質問」の週の数字（アイテム650）: 済んだ週をまだ数えていない時だけ数える（読むだけ・投稿しない）
    qk_py = REPO / "scripts" / "jarvis_kpi_question_weekly.py"
    if qk_py.is_file():
        results["steps"]["kpi_question_weekly"] = run_step(
            "kpi_question_weekly", [exe, str(qk_py), "--push", "--if-due"], timeout=600, dry_run=args.dry_run)

    # 7. WeStudy Drive 添付の取りこぼし（日曜 08:00 失敗／Mac スリープ時）
    if westudy_gdrive_needs_catchup():
        results["steps"]["westudy_gdrive_weekly"] = spawn_westudy_gdrive_weekly(
            dry_run=args.dry_run
        )
    else:
        results["steps"]["westudy_gdrive_weekly"] = "fresh"
        print("# westudy_gdrive: skip (this week's Sunday slot already done)", flush=True)

    # 8. 資産週次（ログインサイト）の取りこぼし
    if portfolio_weekly_needs_catchup():
        results["steps"]["portfolio_weekly"] = spawn_portfolio_weekly(dry_run=args.dry_run)
    else:
        results["steps"]["portfolio_weekly"] = "fresh"
        print("# portfolio_weekly: skip (this week's full collect already done)", flush=True)

    # 8b. ETC 平日朝夕還元（翌月20日付与・20〜26日窓の取りこぼし）
    if etc_rebate_needs_catchup():
        results["steps"]["etc_rebate_monthly"] = spawn_etc_rebate_monthly(
            dry_run=args.dry_run
        )
    else:
        results["steps"]["etc_rebate_monthly"] = "fresh"
        print("# etc_rebate: skip (outside 20–26 or already recorded)", flush=True)

    # 8c. Vポイント定例（ウィンドウC未実施）
    if vpoint_routine_needs_catchup():
        results["steps"]["vpoint_routine"] = spawn_vpoint_routine(dry_run=args.dry_run)
    else:
        results["steps"]["vpoint_routine"] = "fresh"
        print("# vpoint_routine: skip (outside window C or already done)", flush=True)

    # 8c2. 年間特典ウォッチ（毎月28日 09:50 の取りこぼし）
    if card_benefit_needs_catchup():
        results["steps"]["card_benefit_monthly"] = spawn_card_benefit_monthly(
            dry_run=args.dry_run
        )
    else:
        results["steps"]["card_benefit_monthly"] = "fresh"
        print("# card_benefit: skip (before 28th, disabled, or already done)", flush=True)

    # 8d. テイチャン自動抽選（券残 or interval）
    if teiki_draw_needs_catchup():
        results["steps"]["teiki_draw"] = spawn_teiki_draw(dry_run=args.dry_run)
    else:
        results["steps"]["teiki_draw"] = "fresh"
        print("# teiki_draw: skip (not due)", flush=True)

    # 9. 家族コーチ Journal週次 → Notion（日曜 08:00 金締・失敗／Mac スリープ時）
    if family_journal_weekly_needs_catchup():
        results["steps"]["family_journal_weekly"] = spawn_family_journal_weekly(
            dry_run=args.dry_run
        )
    else:
        results["steps"]["family_journal_weekly"] = "fresh"
        print(
            "# family_journal: skip (this week's Sunday 08:00 金締 slot already done)",
            flush=True,
        )

    # 10. アプリ開発 Jarvis向けカード要約（[Grok開発]メール / inbox）
    if APP_DEV_CARDS.is_file() and not (
        (os.environ.get("JARVIS_APP_DEV_CARDS_DISABLE") or "").strip()
        in ("1", "true", "yes")
    ):
        rc_ad = run_step(
            "app_dev_cards",
            [exe, str(APP_DEV_CARDS)],
            timeout=180,
            dry_run=args.dry_run,
        )
        results["steps"]["app_dev_cards"] = rc_ad
        if rc_ad != 0:
            failures += 1
    else:
        results["steps"]["app_dev_cards"] = "skipped"
        print("# app_dev_cards: skip", flush=True)

    # 10b. アプリ開発カード → Todoist apps（launchd と同帯。朝でも取りこぼし防止）
    if APP_DEV_TODOIST.is_file() and not (
        (os.environ.get("JARVIS_APP_DEV_TODOIST_SYNC_DISABLE") or "").strip()
        in ("1", "true", "yes")
    ):
        rc_td = run_step(
            "app_dev_todoist",
            [exe, str(APP_DEV_TODOIST), "--apply"],
            timeout=180,
            dry_run=args.dry_run,
        )
        results["steps"]["app_dev_todoist"] = rc_td
        if rc_td != 0:
            print(f"# app_dev_todoist soft-fail rc={rc_td}", file=sys.stderr)
    else:
        results["steps"]["app_dev_todoist"] = "skipped"
        print("# app_dev_todoist: skip", flush=True)

    # 11. アプリ開発カード → PR／Issue キュー（低=Cloud PR、高=Issue）
    if APP_DEV_QUEUE.is_file() and not (
        (os.environ.get("JARVIS_APP_DEV_QUEUE_DISABLE") or "").strip()
        in ("1", "true", "yes")
    ):
        rc_q = run_step(
            "app_dev_queue",
            [exe, str(APP_DEV_QUEUE)],
            timeout=300,
            dry_run=args.dry_run,
        )
        results["steps"]["app_dev_queue"] = rc_q
        if rc_q != 0:
            failures += 1
    else:
        results["steps"]["app_dev_queue"] = "skipped"
        print("# app_dev_queue: skip", flush=True)

    # 12. 111 夜枠（20:30〜・初回オープンが夜のとき）
    if partner_111_night_needs_catchup():
        results["steps"]["partner_111_night"] = spawn_partner_111_night(
            dry_run=args.dry_run
        )
    else:
        results["steps"]["partner_111_night"] = "fresh"
        print("# partner_111_night: skip (before 20:30 or already done)", flush=True)

    results["ok"] = failures == 0
    results["finished_at"] = now_iso()
    results["failures"] = failures

    if not args.dry_run:
        mark_refreshed_today()
        upsert_sync_meta(results)

    print(
        f"# morning_mac_refresh done ok={results['ok']} failures={failures}",
        flush=True,
    )
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
