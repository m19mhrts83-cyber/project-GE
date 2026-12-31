#!/usr/bin/env python3
"""
Zaim 連携設定ページで、指定口座の「連携データを更新」を押す（Phase1.5〜P2）。

何をする
--------
Zaim の連携設定ページ（https://zaim.net/online_accounts）を Playwright で開き、口座ごとの
メニューから「連携データを更新」を押す。押したあとに OTP・画像認証が出たら、許可された時だけ
決まった手順で入力し、それ以外は人へ回す（依頼の行を作る）。結果は JSON で標準出力に出す。

  cd <リポ> && set -a && source .env.jarvis_private && set +a
  $PY scripts/jarvis_zaim_bank_sync_manual.py --from-stale
  $PY scripts/jarvis_zaim_bank_sync_manual.py --from-stale --try-otp
  $PY scripts/jarvis_zaim_bank_sync_manual.py --names '<口座名の一部>'
  $PY scripts/jarvis_zaim_bank_sync_manual.py --manual-only --headless
  $PY scripts/jarvis_zaim_bank_sync_manual.py --question-only --headless
  $PY scripts/jarvis_zaim_bank_sync_manual.py --keepalive --list --headless   # 先回りの対象を出すだけ（押さない・id と理由だけ）
  $PY scripts/jarvis_zaim_bank_sync_manual.py --question-only --keepalive --headless --lock-wait 120 --wait-sec 420
  （$PY は playwright を入れた Python。Mac では $HOME/selenium_env/venv/bin/python。
    --manual-only は『自動取得非対応』の口座をまとめて更新する。--list を足すと対象を出すだけで押さない。
    画像認証が出るモバイルSuicaと、追加の入力を求めている口座は押さずに人へ回す。値は入力しない。
    例外は YAML の question_auto（許可リスト。入れるのは PayPayカードだけ。Vポイントサイトは mode: observe の見るだけ）の口座:
    1日1回だけ更新を押し、「追加の質問（確認コード）」が出た時だけ iMessage のコードを1回入れる（observe は何も入れずに閉じて、
    監査に真偽だけ残す）。許可リストの口座は1口座ずつ「押す→見届ける→次」で、同じ通知を二度使わない。jarvis_zaim_question_otp.py。
    --question-only はその口座だけを扱う。毎日 12:00 の CSV 取込みの前に runner から動く。
    --keepalive は先回りの更新（アイテム822 段2）: YAML の keepalive_days がある API 銀行の口座のうち、最終更新が
    その日数以上前の口座だけを押す。1口座1日1回・22〜7時なし・1回6件まで。**YAML の keepalive.enabled が true の時だけ**
    押す（--list は enabled に関わらず対象を出すだけ。出力は id と理由だけで、口座名は出さない）。
    止める: JARVIS_ZAIM_KEEPALIVE_DISABLE=1。3日続けて進まない口座は再ログイン台帳で止めて依頼の行を作る）

前提
----
- 初回は zaim_budget_apply.py --login でログイン状態（そのフォルダの .zaim_storage_state.json。
  Cookie。リポに入れない）を作る。ログインの Cookie は約 2 時間で切れるので、ログイン画面が出たら
  1 回だけ入り直す（zaim_budget_apply.ensure_logged_in。ZAIM_LOGIN_EMAIL / ZAIM_PASSWORD を使う。
  値は表示しない）。403・画像認証で止められたら繰り返さず終了コード 2。
- YAML の automation: off / cooldown は --from-stale 時に尊重。
- OTP 値は標準出力・ログに出さない（--try-otp 時も同様）。
- 画像認証は対象外。CSV export と共有ロック（zaim_playwright.lock）。

設定（すべて省略可。見本は config/jarvis_zaim_bank_sync_manual.example.env）
------------------------------------------------------------------------
- 対象口座の既定（--names も --from-stale も無い時。口座名はリポに書かない）:
    1. 環境変数 JARVIS_ZAIM_BANK_SYNC_DEFAULT_NAMES（"|" 区切り）
    2. 非公開ファイル .jarvis_state/zaim_bank_sync_watch.private.json の "default_names"（配列）
       見本: .jarvis_state/zaim_bank_sync_watch.private.example.json
    どちらも無ければ押さずに終了コード 1（--names を渡すよう案内）。
- JARVIS_ZAIM_BANK_SYNC_CFG          口座の YAML（既定: <リポ>/config/zaim_bank_sync_watch.yaml）
- JARVIS_ZAIM_BANK_SYNC_PRIVATE_CFG  上の非公開ファイル（既定: <リポ>/.jarvis_state/zaim_bank_sync_watch.private.json）
- JARVIS_ZAIM_STATE_DIR              stale 一覧と試行記録の置き場（既定: <リポ>/.jarvis_state）
- JARVIS_ZAIM_LOG_DIR                共有ロックの置き場（既定: $HOME/Library/Logs/jarvis_zaim）。
                                     CSV 週次などと同じ場所でないとロックが効かないので、普段は変えない。
- JARVIS_ZAIM_HEADLESS=1             --headless を付けなくても画面なしで動かす
- ZAIM_QUESTION_SENDERS_PAYPAY_CARD   question_auto で許可する送り主（"|" 区切り。.env.jarvis_private だけに置く）。
                                     無ければ自動入力は働かず、今までどおり人へ回す。
- ZAIM_QUESTION_SENDERS_V_POINT       Vポイントサイトの見るだけ（observe）で届いたかを見る送り主（同上。空の間は観察の回で、ちょうど1通届いた時だけ自動で置く）
- JARVIS_ZAIM_QUESTION_DISABLE=1     question_auto を止める
- JARVIS_CAPTCHA_AI=1                --try-captcha-ai を既定で有効にする
- 秘密（OTP を読む Gmail のトークンなど）は .env.jarvis_private と jarvis_login_otp 側が持つ。
  このスクリプトは値を受け取っても表示しない（audit.register_secret で伏せる）。

画面（headless）とロック解除
----------------------------
- --headless（または JARVIS_ZAIM_HEADLESS=1）で画面なしで動く。launchd の金曜 runner はこれで動く。
  既定は画面ありのまま（「手動」で人が様子を見る用途のため）。
- 画面ロック解除・キーチェーンには頼らない。ただし次は人が要る（自動化しない）:
  - Zaim のログインが自動で通らない時（画像認証など）: zaim_budget_apply.py --login を画面ありで行う。
  - 画像認証・パズル型・チェック型: 人へ回す（--try-captcha-ai の時だけ文字入力型を AI が 1 回読む）。
  - SMS の OTP: --try-otp は Messages の chat.db を読むので、実行する Python に
    フルディスクアクセスが要る（ロック中でも読めるが、許可が無いと始めない）。
  - 口座側の追加入力（暗証・質問）: 値は入力せず人へ回す。

終了コード: 0=成功 / 1=失敗・設定不足 / 2=セッション切れ / 3=人の対応が要る口座あり / 4=ロック中
テスト: python -m unittest scripts/tests/test_jarvis_zaim_bank_sync_manual.py（ネット・ブラウザに出ない）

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


def _env_path(name: str, default: Path) -> Path:
    raw = (os.environ.get(name) or "").strip()
    return Path(raw).expanduser() if raw else default


STATE_DIR = _env_path("JARVIS_ZAIM_STATE_DIR", REPO / ".jarvis_state")
STATE_PATH = STATE_DIR / "zaim_bank_sync.json"
AUTO_STATE = STATE_DIR / "zaim_bank_auto.json"
CFG_PATH = _env_path("JARVIS_ZAIM_BANK_SYNC_CFG", REPO / "config" / "zaim_bank_sync_watch.yaml")
# 公開リポに書かない口座名（既定の対象など）。jarvis_zaim_bank_sync_check と同じファイル
PRIVATE_CFG_PATH = _env_path(
    "JARVIS_ZAIM_BANK_SYNC_PRIVATE_CFG", REPO / ".jarvis_state" / "zaim_bank_sync_watch.private.json"
)
LOG_DIR = _env_path("JARVIS_ZAIM_LOG_DIR", Path.home() / "Library" / "Logs" / "jarvis_zaim")
# CSV 週次と共有（同時 Playwright でセッション破壊しない）
PLAYWRIGHT_LOCK = LOG_DIR / "zaim_playwright.lock"
sys.path.insert(0, str(ZAIM_DIR))
sys.path.insert(0, str(REPO / "scripts"))
import zaim_budget_apply as zaim  # noqa: E402
from jarvis_zaim_online_accounts import (  # noqa: E402
    build_snapshot,
    is_automation_off,
    keepalive_cooldown_names,
    keepalive_progress,
    keepalive_settings,
    manual_update_result,
    parse_online_accounts_html,
    save_snapshot,
    select_keepalive,
    select_manual_only,
)
import jarvis_zaim_bank_sync_check as bsc  # noqa: E402  非公開の上書き（apply_private_matches）を共有
import jarvis_captcha as captcha_mod  # noqa: E402
import jarvis_login_otp as login_otp  # noqa: E402
import jarvis_relogin_audit as audit  # noqa: E402
import jarvis_relogin_ledger as ledger  # noqa: E402
import jarvis_zaim_question_otp as question  # noqa: E402
import jarvis_zaim_link_log as linklog  # noqa: E402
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
DEFAULT_NAMES_ENV = "JARVIS_ZAIM_BANK_SYNC_DEFAULT_NAMES"
KEEPALIVE_DISABLE_ENV = "JARVIS_ZAIM_KEEPALIVE_DISABLE"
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


def default_names(
    environ: dict[str, str] | None = None, private_path: Path | None = None
) -> list[str]:
    """--names も --from-stale も無い時の対象。環境変数 → 非公開ファイルの順。無ければ空。"""
    env = os.environ if environ is None else environ
    raw = (env.get(DEFAULT_NAMES_ENV) or "").strip()
    if raw:
        return [n.strip() for n in raw.split("|") if n.strip()]
    path = PRIVATE_CFG_PATH if private_path is None else private_path
    if not path.is_file():
        return []
    try:
        names = json.loads(path.read_text(encoding="utf-8")).get("default_names") or []
        return [str(n).strip() for n in names if str(n).strip()]
    except (OSError, ValueError, TypeError, AttributeError) as e:
        print(f"# {path.name} を読めないので既定の口座なし: {type(e).__name__}", file=sys.stderr)
        return []


def load_cfg() -> dict[str, Any]:
    """名簿 YAML ＋ 非公開の上書き（online_match・match・label・keepalive。人名の入る名前はここだけ）。"""
    if not CFG_PATH.is_file():
        return {}
    cfg = yaml.safe_load(CFG_PATH.read_text(encoding="utf-8")) or {}
    return bsc.apply_private_matches(cfg, PRIVATE_CFG_PATH)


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
    # question_auto の口座は 1 日 1 回の専用の流れ（--manual-only / --question-only）が押す。ここでは押さない
    question_sites = {r.site for r in question.load_rules(cfg)}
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
            if acc.get("id") in question_sites:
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


def needs_login(page) -> bool:
    return bool(zaim.is_login_page(page)) or "kufu.jp/signin" in page.url


def open_session(pw, *, headless: bool):
    """連携設定ページを開く。ログイン画面なら 1 回だけ入り直す。

    戻り値は (browser, ctx, page)。入り直せなければ理由を stderr に出して None（呼び出し側は終了コード 2）。
    """
    # 素の headless Chromium は id.kufu.jp に 403 で弾かれるので、CSV 取込みと同じ開き方をする
    browser, ctx, _ = zaim.open_browser_context(
        pw, headless=headless, connect_cdp=None, storage_state=zaim.STORAGE_STATE
    )
    page = ctx.new_page()
    open_online(page)
    if not needs_login(page):
        return browser, ctx, page
    print("# セッション切れ。1回だけ入り直す", file=sys.stderr)
    why = "入り直した後もログイン画面"
    try:
        zaim.ensure_logged_in(
            page,
            email=zaim.DEFAULT_LOGIN_EMAIL,
            password=zaim.DEFAULT_LOGIN_PASSWORD,
            google_email=zaim.DEFAULT_GOOGLE_EMAIL,
            login_method="email",
            manual=False,
        )
        zaim.save_storage_state(ctx)
        open_online(page)
        if not needs_login(page):
            return browser, ctx, page
    except Exception as exc:
        # 例外の本文は出さない（URL などが入る）
        why = {"http_403": "403 で止められた", "captcha": "画像認証が出た"}.get(
            getattr(exc, "reason", None), type(exc).__name__
        )
    print(f"セッション切れ。再ログインできませんでした（{why}）。繰り返さず終了する。", file=sys.stderr)
    browser.close()
    return None


def press_update(page, row: dict[str, Any], *, before_click=None) -> bool:
    """口座 1 行の「連携データを更新」を押す。行やメニューが 1 つに決まらなければ押さない。

    before_click は押す直前に呼ぶ（時刻と回数の記録用。例外が出たら押さない）。
    """
    if row.get("account"):
        # 完全一致（同じ銀行名の別の口座・名前が前方一致する口座を取り違えない）
        el = page.locator(
            '[class*="accountName"]',
            has_text=re.compile(rf"^\s*{re.escape(row['account'])}\s*$"),
        )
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
    if before_click:
        before_click()
    item.click()
    page.wait_for_timeout(5000)
    return True


def keepalive_block_reason(cfg: dict[str, Any], now: datetime | None = None) -> str:
    """先回りを全体として動かしてよいか。よければ空。理由: disabled_env／disabled／night。"""
    if (os.environ.get(KEEPALIVE_DISABLE_ENV) or "").strip() == "1":
        return "disabled_env"
    if not keepalive_settings(cfg)["enabled"]:
        return "disabled"
    if ledger.is_night(now or datetime.now(JST)):
        return "night"
    return ""


def keepalive_gate(site: str, now: datetime) -> str:
    """再ログイン台帳の判定（1日1回・夜なし・停止中でない・読める）。押してよければ空、だめなら理由の語。"""
    dec = ledger.check(site, now=now, daily_limit=1)
    return "" if dec.ok else dec.reason


def open_keepalive_stop_requests(ids: list[str], cfg: dict[str, Any], *, run_id: str, store=None) -> list[dict]:
    """先回りが続けて進まず止めた口座の「依頼の行」を作る（kind は unknown_screen。何も始めない・口座名は入れない）。"""
    if not ids:
        return []
    try:
        from jarvis_relogin_requests import SupabaseStore, create_request

        store = store or SupabaseStore()
    except Exception:
        return []
    labels = {str(a.get("id") or ""): str(a.get("label") or "") for a in cfg.get("accounts") or [] if isinstance(a, dict)}
    made: list[dict] = []
    for sid in ids:
        try:
            row, _new = create_request(store, site=sid, kind="unknown_screen", label=labels.get(sid) or sid, run_id=run_id)
            made.append(row)
        except Exception:
            continue
    return made


def run_manual_only(
    *,
    headless: bool,
    lock_wait: int,
    wait_sec: int,
    list_only: bool,
    question_only: bool = False,
    ignore_recent: bool = False,
    keepalive: bool = False,
    keepalive_only: bool = False,
) -> int:
    """『自動取得非対応』の口座をまとめて更新し、最終更新が進んだかを画面で確かめる。

    question_auto（許可リスト）の口座は「自動取得非対応」の表示に関係なく 1 日 1 回だけ押し、
    「追加の質問」が出たら確認コードを 1 回だけ入れる。question_only ならその口座だけを扱う。
    keepalive は先回りの更新（YAML の keepalive_days の口座。keepalive.enabled が true の時だけ押す。list_only なら対象を出すだけ）。
    keepalive_only なら先回りだけを扱う（手動口座も確認コードの口座も押さない）。
    """
    cfg = load_cfg()
    rules = [] if keepalive_only else question.load_rules(cfg)
    if (question_only or keepalive_only) and not list_only:
        gates = {r.site: question.ledger_gate(r) for r in rules}
        q_closed = all(w and w != "ledger_unreadable" for w in gates.values())
        k_closed = (not keepalive) or bool(keepalive_block_reason(cfg))
        if q_closed and k_closed:  # 今日はもう押した・夜間・許可リストが空・先回りが無効なら、画面を開かずに終わる
            skipped: dict[str, Any] = dict(gates)
            if keepalive:
                skipped["keepalive"] = keepalive_block_reason(cfg)
            print(json.dumps({"ok": True, "results": [], "skipped": skipped}, ensure_ascii=False))
            return 0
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
            session = open_session(pw, headless=headless)
            if session is None:
                return 2
            browser, ctx, page = session
            accounts = parse_online_accounts_html(page.content())
            if not accounts:
                browser.close()
                print(json.dumps({"ok": False, "reason": "parse_empty"}, ensure_ascii=False))
                return 1
            press, held = select_manual_only(
                [] if (question_only or keepalive_only) else [a for a in accounts if not question.rule_for(rules, a)]
            )
            results = [
                {"name": label(a), "result": "needs_human", "reason": a["reason"]} for a in held
            ]
            q_rules: dict[tuple[str, str], question.Rule] = {}
            for rule in rules:
                rows = [a for a in accounts if question.rule_for([rule], a)]
                verdict, why = question.plan(rule, rows, ignore_recent=ignore_recent)
                if verdict == "press":
                    press.append(rows[0])
                    q_rules[key(rows[0])] = rule
                else:
                    kind = "needs_human" if verdict == "human" else "skipped"
                    results.append({"name": rule.website, "result": kind, "reason": why})
            keep_sel: list[dict[str, Any]] = []  # 先回りで選ばれた口座（id・行・最終更新からの日数）
            keep_held: list[dict[str, Any]] = []
            keep_block = ""
            if keepalive:
                keep_now = datetime.now(JST)
                keep_block = keepalive_block_reason(cfg, keep_now)
                if list_only or not keep_block:  # --list は無効でも対象を出す（有効にする前の目視確認）
                    keep_sel, keep_held = select_keepalive(
                        accounts, cfg, keep_now, load_json(AUTO_STATE), gate=lambda sid: keepalive_gate(sid, keep_now)
                    )
            if list_only:
                browser.close()
                targets = [label(a) for a in press]
                out: dict[str, Any] = {"press": targets, "held": results}
                if keepalive:  # id と理由だけ（口座名は出さない）
                    picked = [{"id": c["id"], "age_days": c["age_days"]} for c in keep_sel]
                    out["keepalive"] = {
                        "enabled": keepalive_settings(cfg)["enabled"],
                        "blocked": keep_block,
                        ("would_press" if keep_block else "press"): picked,
                        "held": keep_held,
                    }
                print(json.dumps(out, ensure_ascii=False, indent=2))
                return 0
            keep: dict[tuple[str, str], dict[str, Any]] = {key(c["row"]): c for c in keep_sel}
            press.extend(c["row"] for c in keep.values())
            # 画面の最終更新は秒まで。同じ書式の文字列で比べる
            started = now_iso()
            waiting: dict[tuple[str, str], dict[str, Any]] = {}
            run_id = audit.new_run_id("zaimq")
            pressed_at: dict[tuple[str, str], float] = {}
            answered: dict[tuple[str, str], tuple[str, float]] = {}  # 質問への結果と時刻（1 回だけ）

            def mark_press(k: tuple[str, str]) -> None:
                # 押す前に数える（途中で落ちても、同じ日にもう一度押さない）
                if k in q_rules:
                    ledger.record_attempt(q_rules[k].site, "pressed", run_id=run_id)
                    pressed_at[k] = time.time()
                elif k in keep:
                    ledger.record_attempt(keep[k]["id"], "keepalive", run_id=run_id)

            keep_no_menu: list[str] = []  # 先回りで、行かメニューが1つに決まらず押せなかった口座の id
            states: dict[tuple[str, str], str] = {}
            now_rows: dict[tuple[str, str], dict[str, Any]] = {}
            used_notices: set[int] = set()  # 使った確認コードの通知の行番号（同じ実行で二度使わない・値ではない）

            def cycle(batch: list[dict[str, Any]], budget_sec: float) -> None:
                """batch の口座を押して、更新されるか人へ回るまで見届ける（budget_sec まで）。"""
                nonlocal accounts
                cur: dict[tuple[str, str], dict[str, Any]] = {}
                for a in batch:
                    k = key(a)
                    try:
                        pressed = press_update(
                            page, a, before_click=(lambda k=k: mark_press(k)) if (k in q_rules or k in keep) else None
                        )
                    except Exception as e:  # noqa: BLE001 — 先回りの記録が書けない時は押さない。他の口座は続ける
                        if k not in keep:
                            raise
                        print(f"# keepalive press skipped: {type(e).__name__}", file=sys.stderr)
                        pressed = False
                    if pressed:
                        cur[k] = a
                        waiting[k] = a
                    elif k in keep:
                        keep_no_menu.append(keep[k]["id"])
                        results.append(
                            {"name": keep[k]["id"], "id": keep[k]["id"], "trigger": "keepalive",
                             "result": "needs_human", "reason": "no_menu"}
                        )
                    else:
                        results.append({"name": label(a), "result": "needs_human", "reason": "no_menu"})
                    open_online(page)
                deadline = time.time() + max(0.0, budget_sec)
                while cur:
                    accounts = parse_online_accounts_html(page.content())
                    now_rows.update({key(a): a for a in accounts})  # 前の組の口座の最後の行も残す
                    for k, before in cur.items():
                        if k not in q_rules:
                            states[k] = manual_update_result(now_rows.get(k), started_at=started)
                            continue
                        result, at = answered.get(k, ("", 0.0))
                        if result and result != "sent":
                            states[k] = "needs_human"
                            continue
                        states[k] = question.row_state(
                            now_rows.get(k),
                            started_at=started,
                            old_notice=before.get("notice"),
                            sent_ago=time.time() - at if result else None,
                            pressed_ago=time.time() - pressed_at[k],
                        )
                        if states[k] == "question":
                            result = question.answer_question(
                                page,
                                q_rules[k],
                                since_epoch=pressed_at[k],
                                budget_sec=deadline - time.time(),
                                run_id=run_id,
                                used=used_notices,
                            )
                            answered[k] = (result, time.time())
                            states[k] = "pending" if result == "sent" else "needs_human"
                    if all(states.get(k) != "pending" for k in cur) or time.time() >= deadline:
                        break
                    # 質問には期限があるので、質問が出うる口座を待っている間は短い間隔で見る
                    quick = any(states.get(k) == "pending" for k in q_rules if k in cur)
                    page.wait_for_timeout(8_000 if quick else 30_000)
                    open_online(page)

            # 確認コードの口座（許可リスト）は、他の口座と混ぜず 1 口座ずつ「押す→見届ける→次」。
            # 同じ送り主から複数の口座に届いても、前の口座のコードを後の口座に入れない。持ち時間は残りを残りの組で分ける
            batches: list[list[dict[str, Any]]] = []
            rest = [a for a in press if key(a) not in q_rules]
            if rest:
                batches.append(rest)
            batches.extend([a] for a in press if key(a) in q_rules)
            total_deadline = time.time() + max(0, wait_sec)
            for i, batch in enumerate(batches):
                cycle(batch, (total_deadline - time.time()) / (len(batches) - i))
            for k, a in waiting.items():
                row = now_rows.get(k) or {}
                _log_pressed(a, k in q_rules, states[k], answered.get(k), cfg, run_id, keepalive=k in keep)
                results.append(
                    {
                        # 先回りの結果は口座名でなく id で残す（ログに口座名を書かない）
                        "name": keep[k]["id"] if k in keep else label(a),
                        **({"id": keep[k]["id"], "trigger": "keepalive"} if k in keep else {}),
                        "result": states[k],
                        "last_updated": row.get("last_updated"),
                        "notice": row.get("notice"),
                        **({"question": answered[k][0]} if k in answered else {}),
                    }
                )
            keep_stopped: list[str] = []
            if keep:
                keep_stopped = finish_keepalive(
                    cfg, keep, waiting, states, keep_no_menu, run_id=run_id,
                )
            if accounts:
                save_snapshot(build_snapshot(accounts))
            zaim.save_storage_state(ctx)
            browser.close()
    finally:
        release_playwright_lock()

    failed = [r for r in results if r["result"] == "pending" or r.get("reason") == "no_menu"]
    summary: dict[str, Any] = {"ok": not failed, "results": results}
    if keepalive:
        summary["keepalive"] = {"blocked": keep_block, "held": keep_held, "stopped": keep_stopped}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if failed:
        return 1
    return 3 if any(r["result"] == "needs_human" for r in results) else 0


def finish_keepalive(
    cfg: dict[str, Any],
    keep: dict[tuple[str, str], dict[str, Any]],
    waiting: dict[tuple[str, str], dict[str, Any]],
    states: dict[tuple[str, str], str],
    no_menu: list[str],
    *,
    run_id: str,
    day: str | None = None,
    store=None,
) -> list[str]:
    """先回りの後始末: 冷却の記録・続けて進まなかった回数・3回で止める（再ログイン台帳の stop＋依頼の行）。

    戻り値は止めた口座の id。値・口座名は残さない（id と状態の語だけ）。
    """
    outcomes: dict[str, str] = {}
    auto = load_json(AUTO_STATE)
    attempts = dict(auto.get("attempts") or {})
    for k, c in keep.items():
        if k in waiting:
            outcomes[c["id"]] = states.get(k, "pending")
            attempts[keepalive_cooldown_names(c["acc"])[0]] = {  # --from-stale と冷却を共有する
                "at": now_iso(), "ok": states.get(k) == "updated", "reason": None, "otp": None,
            }
            audit.record(
                "keepalive_press", run_id=run_id, site=c["id"], step="Z05", actor="program",
                result=states.get(k, "pending"),
            )
    for sid in no_menu:
        outcomes[sid] = "no_menu"
    auto["attempts"] = attempts
    st = keepalive_settings(cfg)
    day = day or datetime.now(JST).strftime("%Y-%m-%d")
    auto, stops = keepalive_progress(auto, outcomes, day=day, stop_after=int(st["stop_after_no_progress"]))
    auto["updated_at"] = now_iso()
    save_json(AUTO_STATE, auto)
    for sid in stops:
        ledger.stop(sid, "keepalive_no_progress", run_id=run_id)
        audit.record(
            "keepalive_stop", run_id=run_id, site=sid, step="Z05", actor="program",
            result="stopped", reason="keepalive_no_progress",
        )
        try:
            linklog.record(sid, "update_press", "keepalive", "stopped", run_id=run_id)
        except Exception:  # noqa: BLE001
            pass
    open_keepalive_stop_requests(stops, cfg, run_id=run_id, store=store)
    return stops


def _log_pressed(
    row: dict[str, Any], is_question: bool, state: str, answered: tuple[str, float] | None,
    cfg: dict[str, Any], run_id: str, *, keepalive: bool = False,
) -> None:
    """押した口座の結果を行動の記録に1行ずつ残す（値なし。書けなくても本線は止めない）。"""
    try:
        key = linklog.account_key(row, cfg)
        trigger = "keepalive" if keepalive else ("question" if is_question else "manual_only")
        linklog.record(key, "update_press", trigger, state, run_id=run_id)
        if answered:
            linklog.record(key, "question_code", trigger, answered[0], run_id=run_id)
    except Exception as e:  # noqa: BLE001
        print(f"# zaim_link_log skip: {type(e).__name__}", file=sys.stderr)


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
        help=f"口座名（部分一致）。省略時は {DEFAULT_NAMES_ENV} か非公開ファイルの default_names（--from-stale 時は stale のみ）",
    )
    ap.add_argument(
        "--manual-only",
        action="store_true",
        help="『自動取得非対応』の口座をまとめて更新（画像認証・追加入力は人へ）",
    )
    ap.add_argument(
        "--question-only",
        action="store_true",
        help="YAML の question_auto の口座だけを 1 日 1 回更新（確認コードは iMessage から 1 回だけ入れる）",
    )
    ap.add_argument(
        "--keepalive",
        action="store_true",
        help="先回りの更新: YAML の keepalive_days がある API 銀行で、最終更新が古い口座だけ押す（keepalive.enabled が true の時だけ。"
        "--list は対象を出すだけ。単独なら先回りだけ、--question-only / --manual-only と一緒ならその口座も扱う）",
    )
    ap.add_argument(
        "--ignore-recent",
        action="store_true",
        help="question_auto の口座を、最終更新が今日でも押す（人の合図で確かめる時だけ。1 日 1 回は守る）",
    )
    ap.add_argument("--list", action="store_true", help="--manual-only / --question-only の対象を出すだけ（押さない）")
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
    ap.add_argument(
        "--headless",
        action="store_true",
        default=os.environ.get("JARVIS_ZAIM_HEADLESS", "").strip() == "1",
        help="画面なしで動かす（JARVIS_ZAIM_HEADLESS=1 でも同じ）",
    )
    args = ap.parse_args(argv)
    headed = not args.headless
    if args.manual_only or args.question_only or args.keepalive:
        return run_manual_only(
            keepalive=args.keepalive,
            keepalive_only=args.keepalive and not (args.manual_only or args.question_only),
            question_only=args.question_only,
            ignore_recent=args.ignore_recent,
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
        names = list(args.names) if args.names else default_names()
        if not names:
            print(
                f"対象の口座がありません。--names か {DEFAULT_NAMES_ENV}、"
                f"または {PRIVATE_CFG_PATH.name} の default_names を設定してください",
                file=sys.stderr,
            )
            return 1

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
            session = open_session(pw, headless=not headed)
            if session is None:
                return 2
            browser, ctx, page = session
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
    try:  # KPI 用の行動の記録（値なし）
        linklog.record_results(results, cfg, trigger="stale" if args.from_stale else "request", run_id=run_id)
    except Exception as e:  # noqa: BLE001
        print(f"# zaim_link_log skip: {type(e).__name__}", file=sys.stderr)
    print(json.dumps(results + skipped, ensure_ascii=False, indent=2))
    if any(r.get("reason") in ("otp_required", "captcha") for r in results):
        return 3
    return 0 if all(r.get("ok") for r in results + skipped) else 1


if __name__ == "__main__":
    raise SystemExit(main())
