#!/usr/bin/env python3
"""Vpass（三井住友カード会員サイト）Myページから Vポイント残高と最短有効期限を読み取り専用で取る（614・2026-11-25）。

位置づけ: Tサイト履歴の「基準日つき残高」の確認用。付与履歴は Vpass では取れない
（調査 2026-11-25: ID連携後の履歴は Vサイトへ誘導される）。ここは残高の照合だけ。
  - 取るもの: Myページの『ご利用状況 ◯年◯月◯日現在』（基準日）・Vポイント残高・最短有効期限
  - 保存: .jarvis_state/vpoint_vpass_balance.json（非公開側。取得日時・基準日・取得元・Tサイトとの照合結果）
  - 照合: 最新の Tサイト履歴（vpoint_tsite_history_*.json）と、基準日が同日なら残高の一致を見る。
          別の日なら「照合できない」（不一致とは書かない）
  - 触らないもの: ポイント交換・支払・チャージ・設定変更は一切しない。ログインとMyページの閲覧のみ
  - 定例（jarvis_vpoint_routine.py）が窓Cの付与サマリと一緒に呼ぶ。成否は assess_fetch で『今回の取得か・基準日が新しいか』を
    見て判定する（exit 0・ファイルがあることだけでは成功にしない）

認証: .env.jarvis_private の VPASS_ID / VPASS_PASSWORD（値は出さない）。
プロファイル: ~/.jarvis_state/chrome_vpass_audit（jarvis_vpoint_audit.py と同じ流儀）。

使い方:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_vpass_balance_fetch.py
  ~/selenium_env/venv/bin/python scripts/jarvis_vpass_balance_fetch.py --json --no-save
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
STATE_DIR = REPO / ".jarvis_state"
OUT_PATH = STATE_DIR / "vpoint_vpass_balance.json"
TSITE_GLOB = "vpoint_tsite_history_*.json"
SOURCE = "vpass_mypage"

_ASOF_RE = re.compile(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*現在")
# 『Vポイント』の直後に数字＋pt が来る行だけ（キャンペーン文の「Vポイントが…」は拾わない）
_BALANCE_RE = re.compile(r"Vポイント\s*([0-9][0-9,]*)\s*pt", re.I)
_EXPIRY_RE = re.compile(r"最短有効期限\s*[：:]\s*(20\d{2})\s*[/年.]\s*(\d{1,2})\s*[/月.]\s*(\d{1,2})")


# 基準日が取得日より何日以上前なら『古い』とするか（Myページは当日現在の表示が基本。休日の反映遅れを見て2日）
MAX_ASOF_LAG_DAYS = 2

# 取得部品の終了コード（main）→ 理由
# 600室の🔴見張り（jarvis_600_red_alert_precheck.LOGIN_RE）は、理由に「ログイン」「認証」があると『人の操作が必要』の
# 赤を1回目の失敗で出す。人の操作が要らない失敗の理由には、その語を入れない（2026-12-25 アイテム589:
# 1つの理由に全部を並べていたため、一時的な失敗が「ログイン切れ」の赤になった）
EXIT_OTHER, EXIT_BUSY, EXIT_NO_CREDENTIALS, EXIT_NOT_LOGGED_IN, EXIT_TIMEOUT = 1, 4, 5, 6, 7
_EXIT_REASONS = {
    EXIT_OTHER: "取得の途中で失敗（一時的な失敗か原因不明）",
    2: "Myページから基準日・残高を読めない（画面の形が変わった可能性）",
    3: "保存の読み戻しで取得日時・残高が一致しない",
    EXIT_BUSY: "Vpass のアクセス集中",
    EXIT_NO_CREDENTIALS: "認証情報が未設定",
    EXIT_NOT_LOGGED_IN: "ログインできていない（パスワード変更・追加認証の可能性）",
    EXIT_TIMEOUT: "画面の応答待ちで時間切れ",
}
# 時間をおけば直りうる失敗（assess_fetch の code）。同じ日の取り直しはこれだけ
TRANSIENT_CODES = frozenset({f"exit_{EXIT_OTHER}", f"exit_{EXIT_BUSY}", f"exit_{EXIT_TIMEOUT}", "run_error"})


class NotLoggedIn(RuntimeError):
    """ログイン操作のあともログイン欄が出ている。"""


class NoCredentials(RuntimeError):
    """VPASS_ID / VPASS_PASSWORD が無い。"""


def exit_code_for(exc: BaseException) -> int:
    if isinstance(exc, NotLoggedIn):
        return EXIT_NOT_LOGGED_IN
    if isinstance(exc, NoCredentials):
        return EXIT_NO_CREDENTIALS
    if "アクセス集中" in str(exc):
        return EXIT_BUSY
    if "Timeout" in type(exc).__name__:  # playwright の TimeoutError も含む
        return EXIT_TIMEOUT
    return EXIT_OTHER


_FAIL_KIND_RE = re.compile(r"^📎 失敗の種類: ([A-Za-z_]{1,40})$", re.M)


def failure_kind(output: str | None) -> str | None:
    """子の出力から例外の型名だけを拾う（本文は URL や画面の文言が混じり得るので使わない）。"""
    m = _FAIL_KIND_RE.findall(output or "")
    return m[-1] if m else None


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def _to_date(y: str, m: str, d: str) -> str | None:
    try:
        return date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def parse_mypage_balance(text: str) -> dict[str, Any]:
    """Myページの本文から基準日・残高・最短有効期限を取る。読めない項目は None。"""
    asof = None
    m = _ASOF_RE.search(text or "")
    if m:
        asof = _to_date(*m.groups())
    balance = None
    m = _BALANCE_RE.search(text or "")
    if m:
        balance = int(m.group(1).replace(",", ""))
    expiry = None
    m = _EXPIRY_RE.search(text or "")
    if m:
        expiry = _to_date(*m.groups())
    return {"asof": asof, "balance_pt": balance, "nearest_expiry": expiry}


def latest_tsite_history(state_dir: Path | None = None) -> dict[str, Any] | None:
    state_dir = state_dir or STATE_DIR
    files = sorted(state_dir.glob(TSITE_GLOB), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in files:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            return data
    return None


def tsite_asof(hist: dict[str, Any] | None) -> str | None:
    raw = str((hist or {}).get("fetched_at") or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(JST)
    return dt.date().isoformat()


def compare_with_tsite(vpass_asof: str | None, vpass_balance: int | None,
                       hist: dict[str, Any] | None) -> dict[str, Any]:
    """基準日が同日の時だけ残高の一致を見る。match: True/False/None（照合できない）。"""
    t_asof = tsite_asof(hist)
    t_bal = (hist or {}).get("balance_pt")
    out: dict[str, Any] = {
        "tsite_asof": t_asof,
        "tsite_balance_pt": t_bal if isinstance(t_bal, int) else None,
        "same_day": None,
        "match": None,
        "reason": "",
    }
    if hist is None:
        out["reason"] = "Tサイト履歴なし"
    elif vpass_asof is None or vpass_balance is None:
        out["reason"] = "Vpass の基準日または残高が読めない"
    elif t_asof is None or out["tsite_balance_pt"] is None:
        out["reason"] = "Tサイトの基準日または残高が読めない"
    else:
        out["same_day"] = vpass_asof == t_asof
        if not out["same_day"]:
            out["reason"] = f"基準日が違う（Vpass {vpass_asof} / Tサイト {t_asof}）ので照合しない"
        else:
            out["match"] = vpass_balance == out["tsite_balance_pt"]
            out["reason"] = "一致" if out["match"] else "同日だが残高が違う"
    return out


def build_record(parsed: dict[str, Any], fetched_at: str,
                 hist: dict[str, Any] | None) -> dict[str, Any]:
    ok = parsed.get("asof") is not None and parsed.get("balance_pt") is not None
    return {
        "ok": ok,
        "fetched_at": fetched_at,
        "asof": parsed.get("asof"),
        "balance_pt": parsed.get("balance_pt"),
        "nearest_expiry": parsed.get("nearest_expiry"),
        "source": SOURCE,
        "tsite_check": compare_with_tsite(parsed.get("asof"), parsed.get("balance_pt"), hist),
    }


def save_verified(record: dict[str, Any], path: Path | None = None) -> bool:
    """保存して読み戻し、取得日時が一致することを確認する。"""
    path = path or OUT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        back = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return back.get("fetched_at") == record.get("fetched_at") and back.get("balance_pt") == record.get("balance_pt")


def _parse_dt(raw: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(raw or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(JST) if dt.tzinfo else dt.replace(tzinfo=JST)


def load_saved(path: Path | None = None) -> dict[str, Any] | None:
    """保存済みの残高記録。無い・壊れている時は None。"""
    try:
        data = json.loads((path or OUT_PATH).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def assess_fetch(*, returncode: int | None, error: str | None, rec: dict[str, Any] | None,
                 not_before: datetime) -> dict[str, Any]:
    """Vpass 残高の取得結果を判定する（614・2026-12-02）。status は success / partial / failed / unverified。

    成功にする条件（すべて）: 子が終了コード0／保存記録が読める／取得日時が not_before 以降（＝今回の取得。
    古い保存ファイルを読んだだけではない）／基準日と残高が読めている／基準日が取得日の
    MAX_ASOF_LAG_DAYS 日以内（かつ取得日より後でない）。
    exit 0 とファイルの存在だけでは成功にしない。理由は reason／code に残す（残高の実額は書かない）。
    """
    def out(status: str, code: str, reason: str) -> dict[str, Any]:
        return {"status": status, "code": code, "reason": reason}

    if error:
        return out("failed", "run_error", f"実行できず: {error}"[:150])
    if returncode not in (0, None):
        return out("failed", f"exit_{returncode}", _EXIT_REASONS.get(returncode, f"終了コード{returncode}"))
    if rec is None:
        return out("unverified", "no_record", "保存記録を読めない（取得できたか確認できない）")
    fetched = _parse_dt(rec.get("fetched_at"))
    if fetched is None:
        return out("unverified", "no_fetched_at", "保存記録に取得日時が無い・読めない")
    if fetched < not_before:
        return out("unverified", "stale_file",
                   f"保存記録の取得日時({fetched.isoformat(timespec='minutes')})が今回の実行より前。今回の取得は確認できない")
    if not rec.get("ok") or rec.get("asof") is None or rec.get("balance_pt") is None:
        return out("failed", "unreadable", "基準日または残高を読めていない")
    try:
        asof = date.fromisoformat(str(rec["asof"]))
    except ValueError:
        return out("failed", "bad_asof", "基準日の形式が不正")
    lag = (fetched.date() - asof).days
    if lag < 0:
        return out("partial", "asof_in_future", f"基準日({asof})が取得日({fetched.date()})より後。読み違えの疑い")
    if lag > MAX_ASOF_LAG_DAYS:
        return out("partial", "asof_stale", f"基準日({asof})が取得日({fetched.date()})より{lag}日前で古い")
    return out("success", "ok", "今回の取得・基準日が新しい")


def compare_label(chk: dict[str, Any] | None) -> str:
    """Tサイトとの照合結果を短い語に（match: True/False/None）。"""
    chk = chk or {}
    if chk.get("match") is True:
        return "一致"
    if chk.get("match") is False:
        return "同日だが残高が違う"
    if chk.get("same_day") is False:
        return "基準日が違うので照合せず"
    return "照合できず"


def fetch_text_for_report(rec: dict[str, Any] | None, assessed: dict[str, Any]) -> str:
    """短報・chat 用の1行（Slack は本人宛なので残高・基準日を出してよい。公開リポ側には実値を持ち込まない）。"""
    if assessed["status"] not in ("success", "partial") or not rec:
        return f"Vpass残高: {assessed['status']}（{assessed['reason']}）"
    chk = rec.get("tsite_check") or {}
    head = "Vpass残高" if assessed["status"] == "success" else f"Vpass残高(部分成功: {assessed['reason']})"
    return (f"{head} {rec.get('balance_pt')}pt・基準日 {rec.get('asof')}・"
            f"Tサイト履歴の基準日 {chk.get('tsite_asof') or '不明'}・照合: {compare_label(chk)}")


def scrape_mypage_text() -> str:
    """ログイン → Myページ本文。ログインとMyページ閲覧のみ（クリックはログインとカード選択だけ）。"""
    from playwright.sync_api import sync_playwright

    from car_loan.chrome_cdp import cdp_ready, start_cdp_chrome, stop_cdp_chrome
    from car_loan.env_state import ENV_FILE, load_env
    import jarvis_vpass_payment_fetch as pay
    import jarvis_vpoint_audit as audit

    env = load_env(ENV_FILE)
    vid = (env.get("VPASS_ID") or "").strip()
    vpw = (env.get("VPASS_PASSWORD") or "").strip()
    if not vid or not vpw:
        raise NoCredentials("未設定: VPASS_ID / VPASS_PASSWORD")

    start_cdp_chrome(audit.CDP_PORT, audit.PROFILE, audit.LOGIN_URL)
    try:
        if not cdp_ready(audit.CDP_PORT):
            raise RuntimeError(f"CDP {audit.CDP_PORT} not ready")
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{audit.CDP_PORT}")
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            audit._login(page, vid, vpw)
            page.goto(audit.MYPAGE_URL, wait_until="domcontentloaded", timeout=90000)
            time.sleep(1.5)
            text = audit._body(page, 20000)
            if "アクセス集中" in text or "つながりにくい" in text:
                raise RuntimeError("Vpass アクセス集中（Myページ）")
            if parse_mypage_balance(text)["balance_pt"] is None:
                if page.locator("input[name='userid']").count() > 0:
                    raise NotLoggedIn("ログイン欄が残っている")
                # カード選択画面が挟まる場合だけ、既存の選択処理を1回使う
                pay._select_olive_inf_if_needed(page)
                page.goto(audit.MYPAGE_URL, wait_until="domcontentloaded", timeout=90000)
                time.sleep(1.5)
                text = audit._body(page, 20000)
            return text
    finally:
        stop_cdp_chrome(audit.PROFILE, audit.CDP_PORT, force=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Vpass Myページから Vポイント残高（基準日つき）を取る")
    ap.add_argument("--json", action="store_true", help="結果を JSON で出す（残高の実額を含む。ログに残さない）")
    ap.add_argument("--no-save", action="store_true", help="state に保存しない")
    args = ap.parse_args(argv)

    try:
        text = scrape_mypage_text()
    except Exception as e:  # noqa: BLE001 - 失敗は1行で返す
        print(f"⚠️ Vpass 残高の取得に失敗: {e}", file=sys.stderr)
        print(f"📎 失敗の種類: {type(e).__name__}", file=sys.stderr)
        return exit_code_for(e)
    rec = build_record(parse_mypage_balance(text), now_iso(), latest_tsite_history())
    if not rec["ok"]:
        # 画面の写しは出さない（残高を含むため）。形が変わった合図だけ返す
        print("⚠️ Myページから基準日・残高を読めませんでした（画面の形が変わった可能性）", file=sys.stderr)
        return 2
    saved = True
    if not args.no_save:
        saved = save_verified(rec)
    if args.json:
        print(json.dumps(rec, ensure_ascii=False, indent=2))
    else:
        chk = rec["tsite_check"]
        print(
            f"✅ Vpass残高 取得OK 基準日={rec['asof']} 最短有効期限={rec['nearest_expiry']} "
            f"Tサイト照合={chk['reason']} 保存={'読み戻しOK' if saved and not args.no_save else ('なし' if args.no_save else '失敗')}"
        )
    return 0 if saved else 3


if __name__ == "__main__":
    sys.exit(main())
