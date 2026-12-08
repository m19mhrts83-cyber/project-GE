#!/usr/bin/env python3
"""
Zaim 連携設定ページで、指定口座の「連携データを更新」を押す（Phase1.5〜P2）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  /Users/matsunomasaharu2/selenium_env/venv/bin/python scripts/jarvis_zaim_bank_sync_manual.py --from-stale
  /Users/matsunomasaharu2/selenium_env/venv/bin/python scripts/jarvis_zaim_bank_sync_manual.py --from-stale --try-otp
  /Users/matsunomasaharu2/selenium_env/venv/bin/python scripts/jarvis_zaim_bank_sync_manual.py --names '★MUFG(アパート経営)'
  /Users/matsunomasaharu2/selenium_env/venv/bin/python scripts/jarvis_zaim_bank_sync_manual.py --manual-only --headless
  （--manual-only は『自動取得非対応』の口座をまとめて更新する。--list を足すと対象を出すだけで押さない。
    画像認証が出るモバイルSuicaと、追加の入力を求めている口座は押さずに人へ回す。値は入力しない）

要: 先に zaim_budget_apply.py --login（セッション切れ時）。
YAML の automation: off / cooldown は --from-stale 時に尊重。
OTP 値は標準出力・ログに出さない（--try-otp 時も同様）。
画像認証は対象外。CSV export と共有ロック（zaim_playwright.lock）。

2026-12-06 アイテム321 P0:
  - コードは jarvis_login_otp（ログイン専用）で取る。「更新」を押した後に届いた物だけ・差出人一致必須・
    振込/送金の語は除外。送金アシストの fetch_otp は使わない。
  - OTP 入力欄/ボタンは YAML の otp_input_selector / otp_submit_selector / otp_submit_text だけ
    （既定は autocomplete=one-time-code の欄 1 つのみ）。見つからない・複数ある時はコードを取らずに人へ。
  - --try-otp は最初に chat.db（フルディスクアクセス）を確かめ、読めない SMS 口座は始めない。
  - 試行は再ログイン台帳（1 サイト 1 日 2 回・夜間なし）と監査ログ（値なし）に残す。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[1]
ZAIM_DIR = REPO / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"
STATE_PATH = REPO / ".jarvis_state" / "zaim_bank_sync.json"
AUTO_STATE = REPO / ".jarvis_state" / "zaim_bank_auto.json"
CFG_PATH = REPO / "config" / "zaim_bank_sync_watch.yaml"
LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_zaim"
# CSV 週次と共有（同時 Playwright でセッション破壊しない）
PLAYWRIGHT_LOCK = LOG_DIR / "zaim_playwright.lock"
sys.path.insert(0, str(ZAIM_DIR))
sys.path.insert(0, str(REPO / "scripts"))
import zaim_budget_apply as zaim  # noqa: E402
from jarvis_zaim_online_accounts import (  # noqa: E402
    build_snapshot,
    is_automation_off,
    manual_update_result,
    parse_online_accounts_html,
    save_snapshot,
    select_manual_only,
)
import jarvis_captcha as captcha_mod  # noqa: E402
import jarvis_login_otp as login_otp  # noqa: E402
import jarvis_relogin_audit as audit  # noqa: E402
from jarvis_relogin_gate import (  # noqa: E402
    account_by_match,
    fill_form,
    gate_names,
    human_otp_step,
    build_human,
    open_help_requests,
    log_attempt,
    normalize_otp_channel,
    resolve_otp_form,
    site_id_for,
)

JST = ZoneInfo("Asia/Tokyo")
ONLINE = "https://zaim.net/online_accounts"
DEFAULT_NAMES = [
    "★MUFG(アパート経営)",
    "★三井住友銀行 刈谷",
    "住信 SBI ネット銀行",
]
OTP_MARKERS = (
    "ワンタイム",
    "認証コード",
    "確認コード",
    "セキュリティコード",
    "SMS",
    "画像認証",
    "キャプチャ",
    "追加認証",
    "本人確認",
)
def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def dismiss(page) -> None:
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)


def load_cfg() -> dict[str, Any]:
    if not CFG_PATH.is_file():
        return {}
    return yaml.safe_load(CFG_PATH.read_text(encoding="utf-8")) or {}


def load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def in_cooldown(auto: dict[str, Any], name: str, hours: int) -> bool:
    attempts = auto.get("attempts") or {}
    row = attempts.get(name) or {}
    at = str(row.get("at") or "")
    if len(at) < 10:
        return False
    try:
        dt = datetime.fromisoformat(at.replace("+0900", "+09:00"))
    except ValueError:
        return False
    return datetime.now(JST) - dt < timedelta(hours=max(1, hours))


def names_from_stale(*, respect_automation: bool = True) -> list[str]:
    """state の stale から更新対象名を取る。automation:off / cooldown は除外。"""
    cfg = load_cfg()
    auto = load_json(AUTO_STATE)
    cooldown_h = int(cfg.get("auto_update_cooldown_hours") or 20)
    data = load_json(STATE_PATH)
    out: list[str] = []
    seen: set[str] = set()
    for row in data.get("stale") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("match") or row.get("csv_name") or "").strip()
        if not name or name in seen:
            continue
        acc = account_by_match(cfg, name)
        if respect_automation and acc:
            if acc.get("unlinkable"):
                continue
            if is_automation_off(acc):
                continue
        if respect_automation and in_cooldown(auto, name, cooldown_h):
            continue
        seen.add(name)
        out.append(name)
    return out


def detect_auth_blocker(page) -> str | None:
    try:
        body = page.locator("body").inner_text(timeout=2000)
    except Exception:
        return None
    for m in OTP_MARKERS:
        if m in body:
            if "画像" in m or "キャプチャ" in m:
                return "captcha"
            return "otp_required"
    return None


def acquire_playwright_lock(*, wait_sec: int = 0) -> bool:
    """mkdir ロック。CSV 週次と共有。取得できなければ False。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + max(0, wait_sec)
    while True:
        try:
            os.mkdir(PLAYWRIGHT_LOCK)
            stamp = PLAYWRIGHT_LOCK / "owner.txt"
            stamp.write_text(f"bank_sync_manual pid={os.getpid()} at={now_iso()}\n", encoding="utf-8")
            return True
        except FileExistsError:
            if time.time() >= deadline:
                return False
            time.sleep(2)


def release_playwright_lock() -> None:
    try:
        for p in PLAYWRIGHT_LOCK.iterdir():
            p.unlink(missing_ok=True)
    except Exception:
        pass
    try:
        PLAYWRIGHT_LOCK.rmdir()
    except Exception:
        pass


def try_fill_otp(
    page, name: str, cfg: dict[str, Any], *, since_epoch: float, run_id: str = ""
) -> dict[str, Any]:
    """YAML otp_channel で OTP 取得→画面入力。値は返さない。

    since_epoch は「連携データを更新」を押した時刻。それより前に届いた物は使わない。
    """
    acc = account_by_match(cfg, name) or {}
    channel = normalize_otp_channel(acc.get("otp_channel"))
    site = site_id_for(acc, name)
    if channel in ("none", "off"):
        return {"otp": "skipped_no_channel"}
    if channel not in ("sms_messages", "gmail_api"):
        return {"otp": "unsupported_channel", "channel": channel}
    hint = str(acc.get("otp_sender_hint") or "")
    digits = acc.get("otp_digits") or (6,)
    # 入力欄とボタンが設定どおりに見つかってから、はじめてコードを取りにいく
    inp, btn, why = resolve_otp_form(page, acc)
    if why != "ok":
        audit.record(
            "otp_form", run_id=run_id, site=site, step="N06", actor="program",
            result="stopped", reason=why, otp_obtained=False, otp_channel=channel,
        )
        return {"otp": "needs_user", "channel": channel, "detail": f"form_{why}"}
    obtained = False
    try:
        code = login_otp.fetch_login_otp(
            otp_channel=channel,
            sender_hint=hint,
            since_epoch=since_epoch,
            digits=digits,
            timeout_sec=60,
        )
        if not code:
            return {"otp": "empty", "channel": channel}
        obtained = True
        audit.register_secret(code)
        ok = fill_form(inp, btn, code, page)
        # メモリ上の code をここで捨てる
        del code
        if not ok:
            return {"otp": "fill_failed", "channel": channel}
        blocker = detect_auth_blocker(page)
        if blocker == "captcha":
            return {"otp": "captcha_after_fill", "channel": channel}
        if blocker == "otp_required":
            return {"otp": "still_required", "channel": channel}
        return {"otp": "submitted", "channel": channel}
    except login_otp.NeedsUserOtp:
        return {"otp": "needs_user", "channel": channel}
    except login_otp.OtpFetchError as e:
        return {"otp": "fetch_failed", "channel": channel, "detail": str(e)}
    except Exception as e:
        return {"otp": "error", "channel": channel, "detail": type(e).__name__}
    finally:
        audit.record(
            "otp_fetch", run_id=run_id, site=site, step="N06", actor="program",
            otp_obtained=obtained, otp_channel=channel,
        )


def update_one(
    page,
    name: str,
    *,
    try_otp: bool,
    cfg: dict[str, Any],
    run_id: str = "",
    human=None,
    try_captcha_ai: bool = False,
) -> dict:
    name_el = page.locator('[class*="accountName"]', has_text=name).first
    if name_el.count() == 0:
        return {"name": name, "ok": False, "reason": "not found"}
    name_el.scroll_into_view_if_needed()
    page.wait_for_timeout(400)
    pulldown = name_el.locator(
        'xpath=following::a[contains(@class,"PulldownMenu")][1]'
    )
    if pulldown.count() == 0:
        return {"name": name, "ok": False, "reason": "no pulldown"}
    pulldown.click()
    page.wait_for_timeout(600)
    clicked = None
    # この時刻より後に届いたコードだけを使う（押す前の古いコードを拾わない）
    clicked_at = time.time()
    # 口座のメニューの項目だけを押す。「データを更新する」は画面上部の全口座ボタンなので押さない
    for label in ("連携データを更新",):
        cand = page.get_by_text(label, exact=False)
        for i in range(cand.count()):
            el = cand.nth(i)
            if el.is_visible():
                clicked_at = time.time()
                el.click()
                clicked = label
                break
        if clicked:
            break
    page.wait_for_timeout(3500)
    blocker = detect_auth_blocker(page)
    if blocker == "captcha":
        # 画像文字（文字入力型）: 人の入力口があれば人が読む。無ければ（許可時だけ）AI が 1 回だけ読む。
        # 外れた・設定が無い・パズル型/チェック型は人へ（依頼の行になる）。
        acc = account_by_match(cfg, name)
        cap = captcha_mod.solve_captcha_step(
            page, acc, human=human,
            ai_reader=captcha_mod.read_with_ai if try_captcha_ai else None,
            detect_blocker=detect_auth_blocker, site=site_id_for(acc, name), run_id=run_id,
        )
        dismiss(page)
        if cap.get("captcha") == "passed":
            return {"name": name, "ok": True, "clicked": clicked, "captcha": "passed", "by": cap.get("by")}
        return {"name": name, "ok": False, "reason": "captcha", "clicked": clicked, **cap}
    if blocker == "otp_required":
        otp_info: dict[str, Any] = {}
        if try_otp:
            print(f"# otp attempt for {name} (code not logged)", file=sys.stderr)
            otp_info = try_fill_otp(
                page, name, cfg, since_epoch=clicked_at, run_id=run_id
            )
        # 自動で取れなかった時、松野さんが［今やる］を押した依頼の中なら、入力ページの値で 1 回だけ入れる
        if otp_info.get("otp") != "submitted" and human is not None:
            acc = account_by_match(cfg, name)
            otp_info = human_otp_step(
                page, acc, human, detect_blocker=detect_auth_blocker,
                site=site_id_for(acc, name), run_id=run_id,
            )
        if otp_info.get("otp") == "submitted":
            dismiss(page)
            return {"name": name, "ok": True, "clicked": clicked, "otp": "submitted", **({"by": "human"} if otp_info.get("by") else {})}
        dismiss(page)
        return {"name": name, "ok": False, "reason": "otp_required", "clicked": clicked, **otp_info}
    dismiss(page)
    return {"name": name, "ok": bool(clicked), "clicked": clicked}


def open_online(page) -> None:
    page.goto(ONLINE, wait_until="networkidle", timeout=90000)
    page.wait_for_timeout(2000)
    dismiss(page)


def press_update(page, row: dict[str, Any]) -> bool:
    """口座 1 行の「連携データを更新」を押す。行やメニューが 1 つに決まらなければ押さない。"""
    if row.get("account"):
        el = page.locator('[class*="accountName"]', has_text=row["account"])
    else:
        el = page.locator(
            '[class*="websiteName"]',
            has_text=re.compile(rf"^\s*{re.escape(row['website'])}\s*$"),
        )
    if el.count() != 1:
        return False
    el.scroll_into_view_if_needed()
    pulldown = el.locator('xpath=following::a[contains(@class,"PulldownMenu")][1]')
    if pulldown.count() == 0:
        return False
    pulldown.click()
    page.wait_for_timeout(600)
    item = page.get_by_text("連携データを更新", exact=True).locator("visible=true")
    if item.count() != 1:
        return False
    item.click()
    page.wait_for_timeout(5000)
    return True


def run_manual_only(*, headless: bool, lock_wait: int, wait_sec: int, list_only: bool) -> int:
    """『自動取得非対応』の口座をまとめて更新し、最終更新が進んだかを画面で確かめる。"""
    if not zaim.STORAGE_STATE.is_file():
        print(f"先に login: {zaim.STORAGE_STATE}", file=sys.stderr)
        return 1
    if not acquire_playwright_lock(wait_sec=lock_wait):
        print(json.dumps({"ok": False, "reason": "playwright_lock_busy"}, ensure_ascii=False))
        return 4

    def key(a: dict[str, Any]) -> tuple[str, str]:
        return (a.get("website") or "", a.get("account") or "")

    def label(a: dict[str, Any]) -> str:
        return a.get("account") or a.get("website") or ""

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=headless)
            ctx = browser.new_context(storage_state=str(zaim.STORAGE_STATE))
            page = ctx.new_page()
            open_online(page)
            if zaim.is_login_page(page) or "kufu.jp/signin" in page.url:
                print("セッション切れ。zaim_budget_apply.py --login を先に。", file=sys.stderr)
                browser.close()
                return 2
            accounts = parse_online_accounts_html(page.content())
            if not accounts:
                browser.close()
                print(json.dumps({"ok": False, "reason": "parse_empty"}, ensure_ascii=False))
                return 1
            press, held = select_manual_only(accounts)
            results = [
                {"name": label(a), "result": "needs_human", "reason": a["reason"]} for a in held
            ]
            if list_only:
                browser.close()
                targets = [label(a) for a in press]
                print(json.dumps({"press": targets, "held": results}, ensure_ascii=False, indent=2))
                return 0
            # 画面の最終更新は秒まで。同じ書式の文字列で比べる
            started = now_iso()
            waiting: dict[tuple[str, str], dict[str, Any]] = {}
            for a in press:
                if press_update(page, a):
                    waiting[key(a)] = a
                else:
                    results.append({"name": label(a), "result": "needs_human", "reason": "no_menu"})
                open_online(page)
            deadline = time.time() + max(0, wait_sec)
            while True:
                accounts = parse_online_accounts_html(page.content())
                now_rows = {key(a): a for a in accounts}
                states = {
                    k: manual_update_result(now_rows.get(k), started_at=started) for k in waiting
                }
                if "pending" not in states.values() or time.time() >= deadline:
                    break
                page.wait_for_timeout(30_000)
                open_online(page)
            for k, a in waiting.items():
                row = now_rows.get(k) or {}
                results.append(
                    {
                        "name": label(a),
                        "result": states[k],
                        "last_updated": row.get("last_updated"),
                        "notice": row.get("notice"),
                    }
                )
            if accounts:
                save_snapshot(build_snapshot(accounts))
            zaim.save_storage_state(ctx)
            browser.close()
    finally:
        release_playwright_lock()

    failed = [r for r in results if r["result"] == "pending" or r.get("reason") == "no_menu"]
    print(json.dumps({"ok": not failed, "results": results}, ensure_ascii=False, indent=2))
    if failed:
        return 1
    return 3 if any(r["result"] == "needs_human" for r in results) else 0


def record_attempts(results: list[dict]) -> None:
    auto = load_json(AUTO_STATE)
    attempts = dict(auto.get("attempts") or {})
    for r in results:
        name = str(r.get("name") or "")
        if not name:
            continue
        attempts[name] = {
            "at": now_iso(),
            "ok": bool(r.get("ok")),
            "reason": r.get("reason"),
            "otp": r.get("otp"),
        }
    auto["attempts"] = attempts
    auto["updated_at"] = now_iso()
    save_json(AUTO_STATE, auto)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--names",
        nargs="*",
        default=None,
        help="口座名（部分一致）。省略時は DEFAULT_NAMES（--from-stale 時は stale のみ）",
    )
    ap.add_argument(
        "--manual-only",
        action="store_true",
        help="『自動取得非対応』の口座をまとめて更新（画像認証・追加入力は人へ）",
    )
    ap.add_argument("--list", action="store_true", help="--manual-only の対象を出すだけ（押さない）")
    ap.add_argument("--wait-sec", type=int, default=300, help="--manual-only の反映確認を待つ秒")
    ap.add_argument(
        "--from-stale",
        action="store_true",
        help=".jarvis_state/zaim_bank_sync.json の stale 口座だけ更新",
    )
    ap.add_argument(
        "--ignore-automation",
        action="store_true",
        help="YAML automation:off / cooldown を無視",
    )
    ap.add_argument(
        "--try-otp",
        action="store_true",
        help="OTP 画面が出たら SMS/Gmail から取得して入力（値は出さない）",
    )
    ap.add_argument(
        "--lock-wait",
        type=int,
        default=0,
        help="Playwright 共有ロック待ち秒（0=即スキップ）",
    )
    ap.add_argument(
        "--try-captcha-ai",
        action="store_true",
        default=os.environ.get("JARVIS_CAPTCHA_AI", "").strip() == "1",
        help="画像文字（文字入力型）を AI に 1 回だけ読ませる（JARVIS_CAPTCHA_AI_CMD が要る。外れたら人へ）",
    )
    ap.add_argument(
        "--request-id",
        default="",
        help="再ログイン依頼の id（松野さんが［今やる］を押した依頼の中で動く時。コードは入力ページから受ける）",
    )
    ap.add_argument("--headed", action="store_true", default=True)
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args(argv)
    headed = not args.headless
    if args.manual_only:
        return run_manual_only(
            headless=args.headless,
            lock_wait=args.lock_wait,
            wait_sec=args.wait_sec,
            list_only=args.list,
        )
    cfg = load_cfg()

    if args.from_stale:
        names = (
            list(args.names)
            if args.names
            else names_from_stale(respect_automation=not args.ignore_automation)
        )
        if not names:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "results": [],
                        "note": "no stale accounts (or all skipped by automation/cooldown)",
                    },
                    ensure_ascii=False,
                )
            )
            return 0
    else:
        names = list(args.names) if args.names else list(DEFAULT_NAMES)

    if not zaim.STORAGE_STATE.is_file():
        print(f"先に login: {zaim.STORAGE_STATE}", file=sys.stderr)
        return 1

    run_id = audit.new_run_id("zaimsync")
    launchd = login_otp.launched_by_launchd()
    # 事前点検・台帳の確認。通らないサイトは始めない（試行回数も使わない）
    names, skipped = gate_names(
        names,
        cfg,
        run_id=run_id,
        launchd=launchd,
        try_otp=args.try_otp,
        enforce_ledger=args.from_stale and not args.ignore_automation,
    )
    if not names:
        print(json.dumps(skipped, ensure_ascii=False, indent=2))
        return 0 if all(r.get("ok") for r in skipped) else 1

    results: list[dict] = []
    human = build_human(args.request_id)
    if not acquire_playwright_lock(wait_sec=args.lock_wait):
        print(
            json.dumps(
                {
                    "ok": False,
                    "reason": "playwright_lock_busy",
                    "lock": str(PLAYWRIGHT_LOCK),
                    "next": "CSV週次または別の銀行更新が実行中。数分後に再試行",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 4

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=not headed)
            ctx = browser.new_context(storage_state=str(zaim.STORAGE_STATE))
            page = ctx.new_page()
            page.goto(ONLINE, wait_until="networkidle", timeout=90000)
            page.wait_for_timeout(2000)
            dismiss(page)
            if zaim.is_login_page(page) or "kufu.jp/signin" in page.url:
                print("セッション切れ。zaim_budget_apply.py --login を先に。", file=sys.stderr)
                browser.close()
                return 2
            for name in names:
                print(f"# update {name}", file=sys.stderr)
                res = update_one(
                    page, name, try_otp=args.try_otp, cfg=cfg, run_id=run_id, human=human,
                    try_captcha_ai=args.try_captcha_ai,
                )
                results.append(res)
                log_attempt(name, cfg, res, run_id=run_id, launchd=launchd)
                if "online_accounts" not in page.url:
                    page.goto(ONLINE, wait_until="domcontentloaded")
                    page.wait_for_timeout(2000)
                    dismiss(page)
            zaim.save_storage_state(ctx)
            browser.close()
    finally:
        release_playwright_lock()

    if not args.request_id:
        open_help_requests(results, cfg, run_id=run_id)
    record_attempts(results)  # クールダウン用。始めなかった口座（skipped）は数えない
    print(json.dumps(results + skipped, ensure_ascii=False, indent=2))
    if any(r.get("reason") in ("otp_required", "captcha") for r in results):
        return 3
    return 0 if all(r.get("ok") for r in results + skipped) else 1


if __name__ == "__main__":
    raise SystemExit(main())
