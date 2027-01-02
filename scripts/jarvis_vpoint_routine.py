#!/usr/bin/env python3
"""
Vポイント定例ルーティン — 自動できること／Jarvis確認が必要なことを切り分けて実行。

【自動（OTP・画面操作なし／または Vpass のみ）】
  A. ウィンドウC（25日〜月末）: 既存 Tサイト履歴／監査から付与サマリを生成 → /vpoint
  B. cadence 差分（既存スナップショット）: open_actions を整理
  C. テイチャン: interval 到来時に Vpass で確認＋券があれば抽選（失敗したら促し）

  A2. Vpass 残高（基準日つき・OTPなし）: 窓Cで今月まだ成功していなければ（24日の Tサイト取得と同じ回に取れていればそれを採用、無ければ）取得し、取得日時・基準日・Tサイト履歴との
      照合を vpoint_monthly.json の vpass_balance と報告に出す。今回の取得で基準日が新しい時だけ成功
      （取れない・古い時は理由つきで成功にしない。付与サマリの成否・月印には影響しない）

【自動にしない（Jarvis ↔ ユーザー）】
  - Tサイト新規スクレイプ（メールOTP）
  - Wallet／Visaタッチ実機確認
  - 選べる特典・NISA評価額帯の設定変更
  - Vpass 深い明細監査の初回／再監査（Chrome 承認が絡む）

使い方:
  python scripts/jarvis_vpoint_routine.py --dry-run
  python scripts/jarvis_vpoint_routine.py --apply --push
  python scripts/jarvis_vpoint_routine.py --force-window-c --apply --push
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_614_display as display614  # noqa: E402
import jarvis_614_ops as ops614  # noqa: E402
import jarvis_614_runlog as runlog614  # noqa: E402
import jarvis_614_verified_state as vs  # noqa: E402
import jarvis_vpass_balance_fetch as vpass614  # noqa: E402
import jarvis_vpoint_tsite_scheduled as tsite614  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
STATE_DIR = REPO / ".jarvis_state"
PRIVATE_ENV = REPO / ".env.jarvis_private"
MONTHLY_PATH = STATE_DIR / "vpoint_monthly.json"
CADENCE_PATH = STATE_DIR / "vpoint_cadence.json"
TEIKI_PATH = STATE_DIR / "teiki_barai_chance.json"
AUDIT_PATH = STATE_DIR / "vpoint_audit_result.json"
HISTORY_GLOB = "vpoint_tsite_history_*.json"
PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"

# 付与サマリ更新窓（月次ウィンドウC）
WINDOW_C_START_DAY = 25

VPASS_BALANCE_PATH_NAME = "vpoint_vpass_balance.json"
TSITE_FETCH_DAY = 24  # Tサイト定期取得の日（launchd vpoint-tsite-fetch）。同じ回で Vpass 残高も取る
VPASS_MAX_TRIES_PER_DAY = 2  # 一時的な失敗だけ、同じ日にもう1回（朝の取りこぼし 05時台 → 09:40 の定例）
VPASS_RETRY_GAP = timedelta(hours=1)
VPASS_SYS = "vpass_balance"  # run 記録の系統（付与サマリの成否と混ぜない）


def load_dotenv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        import re

        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+?)\s*$", line)
        if m and not line.lstrip().startswith("#"):
            out[m.group(1)] = m.group(2).strip().strip("\"'")
    return out


def load_json(path: Path) -> dict[str, Any]:
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_monthly_verified(monthly: dict[str, Any], expect: dict[str, Any]) -> dict[str, Any]:
    """vpoint_monthly.json を tmp→置換で書き、読み戻して expect の項目が今回の値か照合する（工程28）。

    不一致なら取得済みの値を非公開の pending に残し、保存だけ1回やり直す（子の再実行・再取得はしない）。"""

    expect_json = vs.roundtrip(expect)  # tuple→list など JSON を通した姿で照合する

    def verify(read_back: dict[str, Any], _expected: dict[str, Any]) -> list[str]:
        return [f"{k} が今回の値と違う" for k, v in expect_json.items() if read_back.get(k) != v]

    return vs.save_json_verified(
        MONTHLY_PATH, monthly, verify=verify,
        pending_path=MONTHLY_PATH.with_name(MONTHLY_PATH.stem + ".pending.json"), remedy_system="vpoint",
    )


def check_stamp_invariant(
    last_check_c_now: Any, prev: Any, *, stamp_expected: bool, month: str
) -> list[str]:
    """月印 last_check_c は『今月ウィンドウCで付与サマリが成功した』時だけ今月になり、それ以外は動かない（D6）。"""
    if stamp_expected:
        return [] if last_check_c_now == month else ["last_check_c が付いていない（成功したはず）"]
    return [] if last_check_c_now == prev else ["last_check_c が成功でないのに変わった"]


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def month_key(dt: datetime) -> str:
    return dt.strftime("%Y-%m")


def prev_month_key(dt: datetime) -> str:
    y, m = dt.year, dt.month
    if m == 1:
        return f"{y - 1}-12"
    return f"{y}-{m - 1:02d}"


def in_window_c(dt: datetime) -> bool:
    return dt.day >= WINDOW_C_START_DAY


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def latest_tsite_mtime() -> datetime | None:
    files = list(STATE_DIR.glob(HISTORY_GLOB))
    if not files:
        return None
    newest = max(files, key=lambda p: p.stat().st_mtime)
    return datetime.fromtimestamp(newest.stat().st_mtime, tz=JST)


def history_has_month(monthly: dict[str, Any], target: str) -> bool:
    for h in monthly.get("grant_history") or []:
        if isinstance(h, dict) and h.get("target_month") == target and h.get("total_pt") is not None:
            return True
    rc = monthly.get("last_result_c") or {}
    gs = rc.get("grant_summary") if isinstance(rc.get("grant_summary"), dict) else {}
    return gs.get("target_month") == target and gs.get("total_pt") is not None


def run_py(args: list[str], *, timeout: int = 300) -> dict[str, Any]:
    cmd = [str(PY), *args]
    env = os.environ.copy()
    for k, v in load_dotenv(PRIVATE_ENV).items():
        env.setdefault(k, v)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout_tail": (proc.stdout or "")[-1200:],
            "stderr_tail": (proc.stderr or "")[-600:],
        }
    except subprocess.TimeoutExpired as e:
        return {"ok": False, "error": f"timeout: {e}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def vpass_due(prev: Any, now: datetime, *, in_window: bool, force: bool) -> tuple[bool, str]:
    """Vpass 残高をこの定例で取りに行くか。ログインを増やしすぎない（今日試行済み・今月成功済みは取らない）。

    例外は一時的な失敗（アクセス集中・時間切れなど）だけ。1時間以上あけて同じ日に1回だけ取り直す（2026-12-25）。
    ログインできていない・画面の形が変わった失敗は、くり返しても直らないので翌日まで取らない。"""
    if not in_window:
        return False, "窓C外"
    prev = prev if isinstance(prev, dict) else {}
    at = parse_iso(prev.get("checked_at"))
    if at is not None and at.astimezone(JST).date() == now.date() and not force:
        if (prev.get("status") == "failed" and prev.get("code") in vpass614.TRANSIENT_CODES
                and int(prev.get("tries_today") or 1) < VPASS_MAX_TRIES_PER_DAY
                and now - at >= VPASS_RETRY_GAP):
            return True, "今日の1回目が一時的な失敗なので取り直す"
        return False, "今日は試行済み"
    if at is not None and month_key(at.astimezone(JST)) == month_key(now) and prev.get("status") == "success":
        return False, "今月は取得済み"
    return True, "今月まだ成功していない"


def vpass_adopt_from(now: datetime) -> datetime:
    """この日時以降に取れた保存記録は『今回の取得』として採用し、再ログインしない。

    Tサイトの定期取得（毎月24日）の直後に Vpass 残高も取る（2026-12-02）ので、窓C（25日〜）の定例は
    今月24日以降の成功記録を採用する。24日以降でなければ当日だけ（従来どおり）。"""
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if now.day >= TSITE_FETCH_DAY:
        return day_start.replace(day=TSITE_FETCH_DAY)
    return day_start


def fetch_vpass_balance(now: datetime) -> dict[str, Any]:
    """Vpass 残高を確かめて結果を返す（実際のログインは子が行う）。

    今月24日（Tサイト取得日）以降の保存記録が成功基準を満たしていれば、それを採用して再ログインしない
    （24日に取れなかった・古かった時だけ、ここで取り直す）。成功基準は取得時と同じ assess_fetch。"""
    path = STATE_DIR / VPASS_BALANCE_PATH_NAME
    saved = vpass614.load_saved(path)
    adopt_from = vpass_adopt_from(now)
    pre = vpass614.assess_fetch(returncode=0, error=None, rec=saved, not_before=adopt_from)
    if pre["status"] == "success":
        fetched = vpass614._parse_dt((saved or {}).get("fetched_at"))
        same_day = fetched is not None and fetched.date() == now.date()
        res = {**pre, "reused_today": same_day, "rec": saved}
        if not same_day and fetched is not None:
            res["adopted_from"] = fetched.date().isoformat()
            res["reason"] = f"{fetched.date().isoformat()} の取得を採用（再ログインなし）"
        return res
    r = run_py([str(REPO / "scripts" / "jarvis_vpass_balance_fetch.py")], timeout=240)
    rec = vpass614.load_saved(path)
    a = vpass614.assess_fetch(
        returncode=r.get("returncode"), error=r.get("error"), rec=rec,
        not_before=now.replace(microsecond=0),
    )
    kind = vpass614.failure_kind(r.get("stderr_tail"))
    if a["status"] == "failed" and kind:
        a = {**a, "reason": f"{a['reason']}・{kind}"}  # 後から原因を追えるよう例外の型名だけ残す
    return {**a, "reused_today": False, "rec": rec}


def vpass_state_summary(res: dict[str, Any], now: datetime, prev: Any = None) -> dict[str, Any]:
    """vpoint_monthly.json に残す要約。成功・部分成功だけ残高と基準日を載せ、失敗・確認不能は理由だけ
    （古い保存ファイルの残高を今の値として残さない）。"""
    out: dict[str, Any] = {
        "status": res["status"], "code": res["code"], "reason": res["reason"],
        "checked_at": now.isoformat(timespec="seconds"),
        "reused_today": bool(res.get("reused_today")),
    }
    prev = prev if isinstance(prev, dict) else {}
    prev_at = parse_iso(prev.get("checked_at"))
    same_day = prev_at is not None and prev_at.astimezone(JST).date() == now.date()
    out["tries_today"] = (int(prev.get("tries_today") or 1) if same_day else 0) + 1
    if res.get("adopted_from"):
        out["adopted_from"] = res["adopted_from"]  # 24日の取得を採用した時、その日付
    rec = res.get("rec") or {}
    if res["status"] in ("success", "partial") and rec:
        out.update({
            "fetched_at": rec.get("fetched_at"), "asof": rec.get("asof"),
            "balance_pt": rec.get("balance_pt"), "nearest_expiry": rec.get("nearest_expiry"),
            "tsite_check": rec.get("tsite_check"),
        })
    return out


def build_jarvis_asks(
    *,
    env: dict[str, str],
    monthly: dict[str, Any],
    cadence: dict[str, Any],
    teiki: dict[str, Any],
    now: datetime,
    grant_built: bool,
    grant_source: str,
    grant_quality: str = "",
    grant_quality_reason: str = "",
    vpass_balance: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """プログラム化できない／人手確認が必要な項目。"""
    asks: list[dict[str, str]] = []

    tsite_ready = bool(env.get("VPOINT_TSITE_ID"))
    tsite_mt = latest_tsite_mtime()
    if not tsite_ready:
        asks.append(
            {
                "id": "tsite_id",
                "level": "ask",
                "text": "VPOINT_TSITE_ID 未設定。`.env.jarvis_private` に V会員番号を追記してください。",
            }
        )
    elif tsite_mt is None:
        asks.append(
            {
                "id": "tsite_refresh",
                "level": "ask",
                "text": "Tサイト履歴スナップがありません。OTP付きで『Tサイト取って』と Jarvis に依頼してください（付与サマリ精度が上がります）。",
            }
        )
    elif now - tsite_mt > timedelta(days=40):
        asks.append(
            {
                "id": "tsite_stale",
                "level": "suggest",
                "text": f"Tサイト履歴が古い（最終 {tsite_mt.date()}）。ウィンドウC前後に『Tサイト取って』で更新を。",
            }
        )

    if "フォールバック" in (grant_source or "") or "監査" in (grant_source or ""):
        asks.append(
            {
                "id": "grant_fallback",
                "level": "suggest",
                "text": "今月の付与サマリは監査フォールバック／古いデータ依存です。Tサイト更新後に `--force` で再生成できます。",
            }
        )

    if grant_quality in ("partial", "failed"):
        asks.append(
            {
                "id": "grant_partial",
                "level": "ask",
                "text": f"付与サマリは{'部分成功' if grant_quality == 'partial' else '失敗'}（{grant_quality_reason}）。月印は付けていません。『Tサイト取って』で履歴を取り直すと次の定例で成功にできます。",
            }
        )

    if isinstance(vpass_balance, dict) and vpass_balance.get("status") not in (None, "success"):
        asks.append(
            {
                "id": "vpass_balance",
                "level": "suggest",
                "text": f"Vpass残高が取れていません（{vpass_balance.get('reason') or vpass_balance.get('status')}）。"
                        "Tサイト履歴の基準日の確認は取れるまで保留。窓Cの次の定例で再取得します（成功扱いにしていません）。",
            }
        )

    audit_mt = (
        datetime.fromtimestamp(AUDIT_PATH.stat().st_mtime, tz=JST)
        if AUDIT_PATH.is_file()
        else None
    )
    if audit_mt is None or now - audit_mt > timedelta(days=45):
        asks.append(
            {
                "id": "deep_audit",
                "level": "suggest",
                "text": "深いVポイント監査（Vpass明細の／ｉＤ比率など）が古い／無し。『Vポイント監査して』で再突合できます（Walletは勝手に変えません）。",
            }
        )

    for a in (cadence.get("open_actions") or [])[:6]:
        if not isinstance(a, dict) or a.get("status") != "open":
            continue
        aid = str(a.get("id") or "")
        title = str(a.get("title") or aid)
        how = str(a.get("how") or "").strip()
        asks.append(
            {
                "id": f"action:{aid}",
                "level": "ask",
                "text": f"要対応: {title}。次の一手: {how or '—'}（終わったら『{aid} やった』と一声）",
            }
        )

    if not teiki.get("disabled"):
        for s in teiki.get("services") or []:
            if not isinstance(s, dict):
                continue
            st = str(s.get("status") or "")
            if st in ("awaiting_first_charge", "awaiting_registration", "candidate"):
                asks.append(
                    {
                        "id": f"teiki:{s.get('id')}",
                        "level": "suggest",
                        "text": f"テイチャン: {s.get('title') or s.get('id')}（status={st}）。{s.get('note') or ''}",
                    }
                )
        tickets = teiki.get("ticket_count")
        if isinstance(tickets, int) and tickets > 0:
            asks.append(
                {
                    "id": "teiki_draw",
                    "level": "ask",
                    "text": f"テイチャン抽選券が {tickets} 枚残っています。定例が失敗していれば『テイチャン回して』。",
                }
            )

    if in_window_c(now) and monthly.get("last_check_c") != month_key(now) and not grant_built:
        asks.append(
            {
                "id": "window_c_pending",
                "level": "ask",
                "text": "ウィンドウC未実施。定例失敗時は『Vポイント月次やって』と依頼してください。",
            }
        )

    # 重複 id を落とす
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for a in asks:
        if a["id"] in seen:
            continue
        seen.add(a["id"])
        out.append(a)
    return out[:12]


REC: runlog614.RunRecord | None = None
SYS = "vpoint"


def _stage(stage: str, status: str, detail: str = "", code: str | None = None, system: str = SYS) -> None:
    if REC is not None:
        REC.stage(system, stage, status, detail, code)


def lock_path() -> Path:
    return STATE_DIR / "vpoint_routine.lock"


def main() -> int:
    """run を集約記録（P1・工程31）し、同時起動を排他して本体を実行する。記録の失敗で本線は落とさない。"""
    global REC
    argv = sys.argv[1:]
    dry = "--dry-run" in argv or "--apply" not in argv
    REC = runlog614.RunRecord(
        run_id=runlog614.new_run_id(SYS), dry_run=dry,
        trigger="manual" if "--force-window-c" in argv else "auto", script="jarvis_vpoint_routine.py",
    )
    os.environ["JARVIS_614_RUN_ID"] = REC.run_id  # 子（Slack 短報）が同じ run_id を使う
    if dry:
        return _finish(_main())  # 取得・保存を伴わない確認は排他しない
    try:
        with vs.file_lock(lock_path()):  # launchd と朝の取りこぼし起動の同時実行を防ぐ
            return _finish(_main())
    except vs.LockBusy:
        print("⏭ 別の Vポイント定例が実行中のためスキップ（排他）")
        _stage("fetch", "skipped", "別の実行中（排他）")
        return _finish(0)
    except Exception as e:  # noqa: BLE001
        _stage("run", "failed", f"想定外のエラー（{type(e).__name__}）", "unexpected_error")
        ops614.notify_ops(
            system=SYS, stage="Vポイント定例", run_id=REC.run_id,
            cause=f"想定外のエラーで止まった（{type(e).__name__}）",
            next_action="ログ（~/Library/Logs/jarvis_vpoint_routine/）を確認", dry_run=dry,
            watch_covered=True,  # 定例の失敗＝見張りの log:jarvis_vpoint_routine／614 runs が🔴で拾う
        )
        REC.finish()
        raise


def _finish(rc: int) -> int:
    if REC is not None:
        REC.finish()
    return rc


def _main() -> int:
    ap = argparse.ArgumentParser(description="Vポイント定例（自動＋Jarvis促し）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true", help="state 更新・子スクリプト実行")
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--force-window-c", action="store_true", help="窓外でも付与サマリ更新")
    ap.add_argument("--skip-teiki", action="store_true", help="テイチャンブラウザをスキップ")
    ap.add_argument("--skip-cadence", action="store_true")
    ap.add_argument("--target-month", default="", help="付与サマリ対象 YYYY-MM（既定=前月）")
    args = ap.parse_args()

    now = datetime.now(JST)
    env = load_dotenv(PRIVATE_ENV)
    report: dict[str, Any] = {
        "now_jst": now.isoformat(),
        "window_c": in_window_c(now),
        "auto": {},
        "manual": {},
    }

    if ops614.global_stop() or env.get("JARVIS_VPOINT_MONTHLY_DISABLE") == "1" or env.get(
        "JARVIS_VPOINT_ROUTINE_DISABLE"
    ) == "1":
        report["skipped"] = "614 全体停止" if ops614.global_stop() else "disabled"
        _stage("fetch", "skipped", report["skipped"])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    if args.apply and not args.dry_run:
        try:
            ops614.flush_pending()  # 保留中の #ops 通知を再送（全体停止中は何もしない）
        except Exception as e:  # noqa: BLE001
            ops614.emergency_log(f"flush_pending 例外 {type(e).__name__}")
        try:
            # Tサイト取得の 🔴 の後に手で取り直せていたら 🟢 を1回（/kpi/red の赤を閉じる・2026-12-28 アイテム589）
            report["auto"]["tsite_recovery"] = tsite614.close_recovered()
        except Exception as e:  # noqa: BLE001 - 通知の失敗で定例本線を止めない
            report["auto"]["tsite_recovery"] = f"error_{type(e).__name__}"
    monthly = load_json(MONTHLY_PATH)
    if monthly.get("disabled"):
        report["skipped"] = "vpoint_monthly disabled"
        _stage("fetch", "skipped", "vpoint_monthly disabled")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    prev_check_c = monthly.get("last_check_c")
    cadence = load_json(CADENCE_PATH)
    teiki = load_json(TEIKI_PATH)
    target = (args.target_month or "").strip() or prev_month_key(now)
    report["target_month"] = target

    do_window = args.force_window_c or in_window_c(now)
    grant_built = False
    grant_source = ""
    grant_quality = ""  # success / partial / failed（付与サマリを今回作った時だけ）
    grant_quality_reason = ""
    grant_run_failed = False
    save_failed = False  # 保存の読み戻しを確認できなかった時（月印・短報・画面反映を成功として渡さない）

    # --- Auto A: grant summary ---
    need_grant = do_window and (
        args.force_window_c
        or monthly.get("last_check_c") != month_key(now)
        or not history_has_month(monthly, target)
    )
    report["auto"]["grant_summary"] = {
        "planned": need_grant,
        "reason": "window_c" if do_window else "outside_window",
    }
    if need_grant:
        if args.dry_run or not args.apply:
            report["auto"]["grant_summary"]["status"] = "dry_run_or_no_apply"
        else:
            # mark-done only inside real window; force-window-c outside still builds summary
            cmd = [
                str(REPO / "scripts" / "jarvis_vpoint_monthly_check.py"),
                "--build-summary-only",
                "--target-month",
                target,
            ]
            if in_window_c(now) or args.force_window_c:
                # also stamp last_check_c when in window (or forced as monthly run)
                if in_window_c(now):
                    cmd.append("--mark-done")
            r = run_py(cmd, timeout=120)
            report["auto"]["grant_summary"]["result"] = {
                "ok": r.get("ok"),
                "returncode": r.get("returncode"),
            }
            if r.get("ok"):
                grant_built = True
                monthly = load_json(MONTHLY_PATH)
                rc = monthly.get("last_result_c") or {}
                gs = rc.get("grant_summary") or {}
                grant_source = str(gs.get("source_note") or "")
                grant_quality = str(gs.get("quality") or "")
                grant_quality_reason = str(gs.get("quality_reason") or "")
                report["auto"]["grant_summary"]["total_pt"] = gs.get("total_pt")
                report["auto"]["grant_summary"]["source_note"] = grant_source
                report["auto"]["grant_summary"]["quality"] = grant_quality
                report["auto"]["grant_summary"]["history_asof"] = gs.get("history_asof")
                report["auto"]["grant_summary"]["quality_reason"] = grant_quality_reason
            else:
                grant_run_failed = True

    # run 記録（工程31）: 付与サマリ（窓C）の取得品質を『取得』工程として独立に残す
    if not need_grant:
        _stage("fetch", "skipped", "窓C外または今月は実施済み")
    elif args.dry_run or not args.apply:
        _stage("fetch", "not_applicable", "dry-run／--apply なし")
    elif grant_run_failed or grant_quality == "failed":
        _stage("fetch", "failed", grant_quality_reason or "付与サマリの生成に失敗", "grant_summary_failed")
    elif grant_quality == "partial":
        _stage("fetch", "partial", grant_quality_reason or "付与サマリが完全でない（履歴が古い等）", "grant_summary_partial")
    elif grant_built:
        _stage("fetch", "success", "付与サマリ生成（基準日が対象月末以降）")
    else:
        _stage("fetch", "unverified", "付与サマリの結果を確認できず")

    # --- Auto A2: Vpass 残高（基準日つき・OTPなし）。付与サマリの成否・月印には影響させない ---
    vpass_res: dict[str, Any] | None = None  # 今回取りに行った時だけ
    vpass_summary: dict[str, Any] | None = None
    prev_vpass = monthly.get("vpass_balance")
    if env.get("JARVIS_VPASS_BALANCE_DISABLE") == "1":
        report["auto"]["vpass_balance"] = {"planned": False, "reason": "disabled"}
        _stage("fetch", "skipped", "停止スイッチ JARVIS_VPASS_BALANCE_DISABLE", system=VPASS_SYS)
    else:
        due, due_why = vpass_due(prev_vpass, now, in_window=do_window, force=args.force_window_c)
        report["auto"]["vpass_balance"] = {"planned": due, "reason": due_why}
        if not due:
            _stage("fetch", "skipped", due_why, system=VPASS_SYS)
        elif args.dry_run or not args.apply:
            report["auto"]["vpass_balance"]["status"] = "dry_run_or_no_apply"
            _stage("fetch", "not_applicable", "dry-run／--apply なし（ログインしない）", system=VPASS_SYS)
        else:
            try:
                vpass_res = fetch_vpass_balance(now)
            except Exception as e:  # noqa: BLE001 - Vpass の失敗で定例本線を止めない
                vpass_res = {"status": "failed", "code": "unexpected_error",
                             "reason": f"想定外のエラー（{type(e).__name__}）", "rec": None}
            vpass_summary = vpass_state_summary(vpass_res, now, prev_vpass)
            report["auto"]["vpass_balance"].update({
                "status": vpass_res["status"], "code": vpass_res["code"], "reason": vpass_res["reason"],
                "reused_today": bool(vpass_res.get("reused_today")),
                "text": vpass614.fetch_text_for_report(vpass_res.get("rec"), vpass_res),
            })
            _stage("fetch", vpass_res["status"], vpass_res["reason"],
                   None if vpass_res["status"] == "success" else f"vpass_{vpass_res['code']}", system=VPASS_SYS)

    # --- Auto B: cadence (state-only, no browser) ---
    if not args.skip_cadence and not cadence.get("disabled"):
        if args.dry_run or not args.apply:
            report["auto"]["cadence"] = {"status": "dry_run_or_no_apply"}
        else:
            # 間隔ゲート付き差分更新。--mark-prompted はパートナー確認用なので付けない
            r = run_py(
                [
                    str(REPO / "scripts" / "jarvis_vpoint_cadence_check.py"),
                    "--force",
                ],
                timeout=60,
            )
            report["auto"]["cadence"] = {
                "ok": r.get("ok"),
                "stdout_empty": not (r.get("stdout_tail") or "").strip(),
            }
            cadence = load_json(CADENCE_PATH)

    # --- Auto C: teiki when due ---
    teiki_due = False
    if not args.skip_teiki and not teiki.get("disabled"):
        last = parse_iso(str(teiki.get("last_check_at") or ""))
        interval = int(teiki.get("interval_days") or 7)
        if last is None or now - last >= timedelta(days=interval):
            teiki_due = True
        report["auto"]["teiki"] = {"due": teiki_due, "interval_days": interval}
        if teiki_due:
            if args.dry_run or not args.apply:
                report["auto"]["teiki"]["status"] = "dry_run_or_no_apply"
            else:
                r = run_py(
                    [
                        str(REPO / "scripts" / "jarvis_teiki_barai_chance.py"),
                        "--run",
                        "--push",
                    ],
                    timeout=300,
                )
                report["auto"]["teiki"]["result"] = {
                    "ok": r.get("ok"),
                    "stderr_tail": r.get("stderr_tail"),
                }
                _stage("fetch", "success" if r.get("ok") else "failed", "テイチャン確認・抽選（Vpass）",
                       None if r.get("ok") else "teiki_failed", system="teiki")
                if not r.get("ok"):
                    report["auto"]["teiki"]["fallback"] = (
                        "ブラウザ失敗 → Jarvis促し（『テイチャン回して』）"
                    )
                teiki = load_json(TEIKI_PATH)

    # --- Manual prompts ---
    # refresh grant_source if we didn't build
    if not grant_source:
        rc = monthly.get("last_result_c") or {}
        gs = rc.get("grant_summary") or {}
        grant_source = str(gs.get("source_note") or "")

    asks = build_jarvis_asks(
        env=env,
        monthly=monthly,
        cadence=cadence,
        teiki=teiki,
        now=now,
        grant_built=grant_built,
        grant_source=grant_source,
        grant_quality=grant_quality,
        grant_quality_reason=grant_quality_reason,
        vpass_balance=vpass_summary,
    )
    report["manual"]["jarvis_asks"] = asks
    report["manual"]["split"] = {
        "auto_ok": [
            "付与サマリ生成（既存履歴／監査フォールバック）",
            "cadence open_actions の差分整理",
            "テイチャン確認・抽選（Vpass・interval到来時）",
            "Vpass残高（基準日つき）の取得（窓C・今月まだ成功していない時。Tサイト履歴の基準日の確認用）",
            "ダッシュボード /vpoint 反映",
        ],
        "needs_jarvis_user": [
            "Tサイト履歴の新規取得（メールOTP）",
            "Visaタッチ実機確認・Wallet設定",
            "選べる特典／NISA評価額帯の設定変更",
            "Vpass深い明細監査の再実施",
            "テイチャン各サービスの公式サイトでのカード変更",
        ],
    }

    if args.apply and not args.dry_run:
        routine_fields = {
            "last_routine_at": now_iso(),
            "jarvis_asks": asks,
            "routine_split": report["manual"]["split"],
        }
        if vpass_summary is not None:
            routine_fields["vpass_balance"] = vpass_summary  # 今回取りに行った時だけ（試行しない日は前回分を残す）
        # F3: PDCA は子プロセスが state を読み直して書く。先に保存しておかないと
        # 直後の load_json で last_routine_at／asks が消える（11/23 に確認）。
        monthly = load_json(MONTHLY_PATH)
        monthly.update(routine_fields)
        # 保存は読み戻して照合する（P0b・工程28）。last_routine_at／asks が今回の値か
        pre_save = save_monthly_verified(monthly, dict(routine_fields))
        # PDCA ボード（良かった点／要改善／次の一手）
        pdca_r = run_py(
            [str(REPO / "scripts" / "jarvis_vpoint_pdca.py"), "--apply"],
            timeout=60,
        )
        report["auto"]["pdca"] = {"ok": pdca_r.get("ok")}
        monthly = load_json(MONTHLY_PATH)
        monthly.update(routine_fields)  # 子の書き込みで落ちていても保つ
        report["manual"]["pdca_board"] = monthly.get("pdca_board")
        # last_check_c は今回の付与サマリが成功した時だけ今月になる（子が書いた値を検査）
        stamp_expected = bool(grant_built and in_window_c(now) and grant_quality == "success")
        stamp_errors = check_stamp_invariant(
            monthly.get("last_check_c"), prev_check_c, stamp_expected=stamp_expected, month=month_key(now)
        )
        expect = dict(routine_fields)
        expect["last_check_c"] = monthly.get("last_check_c")
        final_save = save_monthly_verified(monthly, expect)
        save_errors = [*stamp_errors, *final_save["errors"]]
        report["save_verify"] = {
            "ok": bool(final_save["ok"]) and not stamp_errors,
            "first_save_ok": bool(pre_save["ok"]),
            "attempts": final_save["attempts"],
            "errors": save_errors,
        }
        if not report["save_verify"]["ok"]:
            save_failed = True
        _stage("save", "success" if final_save["ok"] else "failed", "tmp→置換で保存",
               None if final_save["ok"] else "save_verify_mismatch")
        _stage("save_verify", "success" if report["save_verify"]["ok"] else "failed",
               "; ".join(save_errors)[:150] or "読み戻し照合 OK",
               None if report["save_verify"]["ok"] else "save_verify_mismatch")
        stamped_now = monthly.get("last_check_c") == month_key(now) and prev_check_c != month_key(now)
        _stage("stamp", "success" if stamped_now else "skipped",
               f"{month_key(now)} の月印" if stamped_now else "月印なし（成功でない／窓外／今月は済み）")

        # human-readable block for chat / logs
        lines = [
            "---",
            "📎 Vポイント定例",
            f"- 対象付与月: {target}",
            f"- ウィンドウC: {'該当' if in_window_c(now) else '対象外'}",
            f"- 付与サマリ自動: {'実施' if grant_built else ('予定のみ' if need_grant else 'スキップ')}",
        ]
        if grant_quality in ("partial", "failed"):
            lines.append(
                f"- 付与サマリの結果: {'部分成功' if grant_quality == 'partial' else '失敗'}（{grant_quality_reason}）"
            )
        if vpass_res is not None:
            lines.append("- " + report["auto"]["vpass_balance"]["text"])
        elif report["auto"].get("vpass_balance", {}).get("reason") == "今日は試行済み":
            lines.append("- Vpass残高: 今日は試行済み（再ログインしない）")
        if save_failed:
            lines.append(
                "- ⚠ 保存の読み戻しで不一致（" + "; ".join(report["save_verify"]["errors"])[:150]
                + "）。定例の結果を成功として扱いません"
            )
        if asks:
            lines.append("- Jarvis確認が必要なこと:")
            for a in asks[:8]:
                lines.append(f"  · [{a['level']}] {a['text']}")
        else:
            lines.append("- Jarvis確認: なし（自動範囲のみ）")
        lines.append("---")
        report["chat_block"] = "\n".join(lines)
        # PDCA ブロックも末尾に（stdout に二重でも可）
        if monthly.get("pdca_board"):
            pdca_out = run_py([str(REPO / "scripts" / "jarvis_vpoint_pdca.py")], timeout=30)
            if pdca_out.get("stdout_tail"):
                # format_block は先頭〜なので再実行ではなく board から短く
                board = monthly["pdca_board"]
                plines = ["", "📎 PDCA 要約"]
                for w in (board.get("wins") or [])[:3]:
                    plines.append(f"  ✅ {w.get('title')}")
                for g in (board.get("gaps") or [])[:3]:
                    plines.append(f"  ⚠️ {g.get('title')}")
                for n in board.get("next_actions") or []:
                    plines.append(f"  → {n.get('title')}: {n.get('how')}")
                report["chat_block"] += "\n" + "\n".join(plines)
        print(report["chat_block"])
        print()

    if args.push and args.apply and not args.dry_run:
        if save_failed:
            # 保存を確認できない state を画面へ渡さない
            report["push"] = {"ok": False, "skipped": "save_verify_failed"}
            _stage("push", "skipped", "保存を確認できないため画面へ渡さない")
            _stage("display", "skipped", "保存を確認できないため画面へ渡さない")
        else:
            # 保存済み state から push → 実表示（/vpoint の行）を読み戻して照合。不一致は最大1回再 push。
            # 失敗しても取得・保存・月印は取り消さない
            sync = display614.sync_and_verify(["vpoint"], remedy_system=SYS)
            report["push"] = {"ok": sync["push"] == "success", **{k: sync[k] for k in ("display", "attempts", "error")}}
            _stage("push", "success" if sync["push"] == "success" else "failed", f"{sync['attempts']}回目まで",
                   None if sync["push"] == "success" else "push_failed")
            disp = {"success": "success", "failed": "failed"}.get(sync["display"], "unverified")
            _stage("display", disp, sync["error"] or "画面の行を読み戻して一致",
                   None if disp == "success" else f"display_{sync['display']}")
            if sync["push"] != "success" or sync["display"] == "failed":
                ops614.notify_ops(
                    system=SYS, stage="n17/18 画面反映", run_id=REC.run_id if REC else "-",
                    cause=sync["error"] or "画面反映を確認できず（取得・保存は済み）",
                    next_action="/vpoint を確認。保存済み state から再 push（dashboard_push.py --watch-only）",
                )
        # 614 ポイント・還元ウォッチ係 → Slack #report（失敗しても本線は止めない）
        asks = (report.get("manual") or {}).get("jarvis_asks") or []
        if not isinstance(asks, list):
            asks = []
        note_bits = ["月末の定例チェック（25日〜末日）"]
        if report.get("auto", {}).get("grant_summary", {}).get("status"):
            note_bits.append(f"付与={report['auto']['grant_summary']['status']}")
        # 結果語は成功(checked)／部分成功(partial)／失敗(failed)（D6・n27）。
        # 月印が付かなかった日を『定例ウォッチ更新』と読ませない。
        if vpass_res is not None:
            note_bits.append(report["auto"]["vpass_balance"]["text"])
        slack_outcome, slack_extra = "checked", []
        if save_failed:
            slack_outcome = "failed"
            slack_extra = [
                "--error",
                ("Vポイント state の保存を読み戻して確認できず: " + "; ".join(report["save_verify"]["errors"]))[:150],
            ]
        elif grant_run_failed or grant_quality == "failed":
            slack_outcome = "failed"
            slack_extra = [
                "--error",
                (grant_quality_reason or "付与サマリの生成に失敗")[:150],
            ]
        elif grant_quality == "partial":
            slack_outcome = "partial"
            slack_extra = ["--reason", grant_quality_reason[:150]]
        slack_cmd = [
            str(REPO / "scripts" / "jarvis_points_rebate_slack_report.py"),
            "--kind",
            "vpoint",
            "--outcome",
            slack_outcome,
            *slack_extra,
            "--asks",
            str(len(asks)),
            "--note",
            " · ".join(note_bits)[:300],
        ]
        report["slack"] = run_py(slack_cmd, timeout=60)
        src = report["slack"].get("returncode")
        if report["slack"].get("ok"):
            _stage("slack", "success", f"短報（結果語={slack_outcome}・投稿は失敗の時だけ）")
        elif src == 5:
            _stage("slack", "skipped", "614 全体停止中のため送らず")
        elif src == 4:
            _stage("slack", "unverified", "投稿結果不明（再投稿していない）", "post_unknown")
        elif src == 3:
            _stage("slack", "failed", "控えを保存できず投稿を保留", "archive_failed")
        else:
            _stage("slack", "failed", f"exit {src}", "post_failed")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if save_failed else 0


if __name__ == "__main__":
    sys.exit(main())
