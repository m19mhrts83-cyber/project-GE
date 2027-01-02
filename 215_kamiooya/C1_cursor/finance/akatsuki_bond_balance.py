#!/usr/bin/env python3
"""
あかつき証券のマイページから債券残高合計を取得する。

前提:
- Playwright が利用可能な Python 環境で実行する
- 認証情報は .env.akatsuki などのローカルファイルで管理する
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import time
from urllib.parse import urljoin

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_LOGIN_URL = "https://akatsuki-sec.starmf.jp/web/rmfCmnCauSysLgiInitAction.do"
DEFAULT_ENV_PATH = SCRIPT_DIR / ".env.akatsuki"
DEFAULT_STORAGE_STATE = SCRIPT_DIR / ".akatsuki_storage_state.json"
DEFAULT_DEBUG_DIR = SCRIPT_DIR / "debug"

BOND_KEYWORDS = ("債券", "外国債", "国内債", "公社債")
AMOUNT_HEADER_KEYWORDS = ("評価額", "時価", "残高", "現在額", "金額", "取得金額")
AMOUNT_HEADER_EXCLUDE = ("利率", "償還", "単価", "数量", "額面", "クーポン", "利回り")


@dataclass
class BalanceResult:
    total_jpy: int
    amount_rows: list[int]
    source_url: str
    parser_mode: str
    category: str = ""
    pl_jpy: int | None = None
    cost_jpy: int | None = None
    coupon_pct: float | None = None
    face_usd: int | None = None
    fx_jpy_per_usd: float | None = None
    # MRF/お預り金等。債券の評価額（total_jpy）には足さない。画面から読めなければ None
    deposit_jpy: int | None = None
    deposits: list[dict[str, Any]] = field(default_factory=list)


def _first_number(text: str) -> float | None:
    m = re.search(r"[-+]?\d[\d,]*(?:\.\d+)?", text or "")
    return float(m.group(0).replace(",", "")) if m else None


def parse_deposits(
    summary_rows: list[dict[str, str]], detail_rows: list[list[str]]
) -> tuple[int | None, list[dict[str, Any]]]:
    """「MRF/お預り金等」の円評価の合計と、通貨ごとの内訳を返す。読めなければ (None, [])。"""
    deposits: list[dict[str, Any]] = []
    for cells in detail_rows:
        if len(cells) < 3 or "円" not in cells[2] or not ("預り金" in cells[0] or "MRF" in cells[0]):
            continue
        amount, value = _first_number(cells[1]), _first_number(cells[2])
        if not amount and not value:
            continue
        currency = "USD" if "米ドル" in cells[0] else "JPY" if cells[0] in ("お預り金", "MRF（口）") else "other"
        deposits.append({"name": cells[0], "currency": currency, "amount": amount, "value_jpy": int(value or 0)})
    for row in summary_rows:
        if "お預り金" in (row.get("category") or ""):
            value = _first_number(row.get("eval") or "")
            if value is not None:
                return int(value), deposits
    return None, deposits


def _extract_deposit_rows(page) -> list[list[str]]:
    """「MRF/お預り金等」の明細表（#mrf）の行。[商品分類, 残高, 評価額, 評価レート]"""
    return page.evaluate(
        r"""
() => Array.from(document.querySelectorAll('#mrf .hidden-sd table tbody tr')).map((tr) =>
  Array.from(tr.querySelectorAll('th,td')).map((c) => (c.innerText || '').replace(/\s+/g, ' ').trim())
).filter((r) => r.length >= 3)
"""
    )


def _extract_bond_detail_meta(page) -> dict[str, Any]:
    """外国債券銘柄表から取得金額・利率・数量・評価レートを拾う。"""
    raw = page.evaluate(
        """
() => {
  const out = { cost: null, coupon: null, qty: null, fx: null, pl: null, value: null };
  const costNodes = Array.from(document.querySelectorAll('[data-title="取得金額"]'));
  for (const n of costNodes) {
    const t = (n.innerText || '').replace(/\\s+/g, '');
    const m = t.match(/([\\d,]+)円/);
    if (m) { out.cost = m[1].replace(/,/g, ''); break; }
  }
  const plNodes = Array.from(document.querySelectorAll('[data-title="評価損益"]'));
  for (const n of plNodes) {
    const t = (n.innerText || '').replace(/\\s+/g, '');
    const m = t.match(/([+-]?[\\d,]+)/);
    if (m) { out.pl = m[1].replace(/,/g, ''); break; }
  }
  const valNodes = Array.from(document.querySelectorAll('[data-title="評価額"]'));
  for (const n of valNodes) {
    const t = (n.innerText || '').replace(/\\s+/g, '');
    const m = t.match(/([\\d,]+)円/);
    if (m) { out.value = m[1].replace(/,/g, ''); break; }
  }
  const body = document.body ? (document.body.innerText || '') : '';
  const coup = body.match(/\\[利率\\]\\s*([0-9.]+)\\s*%/);
  if (coup) out.coupon = coup[1];
  const fx = body.match(/([0-9.]+)\\s*円\\/米ドル/);
  if (fx) out.fx = fx[1];
  // 数量セル（外国債券表の数量列）
  const qtyCell = document.querySelector('#foreign-bond [headers*="th3"], #foreign-bond td.txt-num');
  if (qtyCell) {
    const qm = (qtyCell.innerText || '').replace(/,/g, '').match(/\\b(\\d{4,})\\b/);
    if (qm) out.qty = qm[1];
  }
  if (!out.cost) {
    const m2 = body.match(/取得金額[^\\d\\n]{0,20}([\\d,]+)円/);
    if (m2) out.cost = m2[1].replace(/,/g, '');
  }
  return out;
}
"""
    )
    meta: dict[str, Any] = {}
    if raw.get("cost"):
        try:
            meta["cost_jpy"] = int(str(raw["cost"]).replace(",", ""))
        except ValueError:
            pass
    if raw.get("pl") is not None and str(raw.get("pl")).strip() != "":
        try:
            meta["pl_jpy"] = int(str(raw["pl"]).replace(",", ""))
        except ValueError:
            pass
    if raw.get("value"):
        try:
            meta["detail_value_jpy"] = int(str(raw["value"]).replace(",", ""))
        except ValueError:
            pass
    if raw.get("coupon"):
        try:
            meta["coupon_pct"] = float(raw["coupon"])
        except ValueError:
            pass
    if raw.get("qty"):
        try:
            meta["face_usd"] = int(str(raw["qty"]).replace(",", ""))
        except ValueError:
            pass
    if raw.get("fx"):
        try:
            meta["fx_jpy_per_usd"] = float(raw["fx"])
        except ValueError:
            pass
    return meta


def _resolve_cost_jpy(
    value_jpy: int,
    pl_jpy: int | None,
    detail_cost: int | None,
) -> int | None:
    if detail_cost is not None and detail_cost > 0:
        return detail_cost
    if pl_jpy is not None:
        # 評価損益が取れているときだけ原価を復元（0 は「本当に損益ゼロ」の可能性もあるが、
        # summary 誤検知で 0 になることがあるため、detail 優先）
        return value_jpy - pl_jpy
    return None


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'\"")
        if key and value and key not in os.environ:
            os.environ[key] = value


def _parse_yen_int(text: str) -> list[int]:
    out: list[int] = []
    for match in re.finditer(r"[-+]?\d[\d,]{2,}(?:\.\d+)?", text):
        raw = match.group(0).replace(",", "")
        try:
            value = int(float(raw))
        except ValueError:
            continue
        if value > 0:
            out.append(value)
    return out


def _text_has_any(text: str, words: tuple[str, ...]) -> bool:
    return any(word in text for word in words)


def _guess_amount_column(headers: list[str]) -> int | None:
    for idx, header in enumerate(headers):
        if _text_has_any(header, AMOUNT_HEADER_KEYWORDS) and not _text_has_any(
            header, AMOUNT_HEADER_EXCLUDE
        ):
            return idx
    return None


def _extract_amounts_from_tables(tables: list[dict[str, Any]]) -> tuple[list[int], str]:
    matched_amounts: list[int] = []
    mode = "row-max-fallback"
    for table in tables:
        headers = [str(x).strip() for x in table.get("headers", [])]
        rows = [[str(c).strip() for c in row] for row in table.get("rows", [])]
        if not rows:
            continue

        amount_col = _guess_amount_column(headers) if headers else None
        if amount_col is not None:
            mode = "header-column"

        for row in rows:
            row_text = " ".join(row)
            if not _text_has_any(row_text, BOND_KEYWORDS):
                continue

            nums: list[int] = []
            if amount_col is not None and amount_col < len(row):
                nums = _parse_yen_int(row[amount_col])
            if not nums:
                nums = _parse_yen_int(row_text)
                nums = [n for n in nums if n >= 10000]
            if nums:
                matched_amounts.append(max(nums))

    if matched_amounts:
        return matched_amounts, mode

    flat_blocks: list[str] = []
    for table in tables:
        for row in table.get("rows", []):
            text = " ".join(str(c).strip() for c in row)
            if _text_has_any(text, BOND_KEYWORDS):
                flat_blocks.append(text)
    for text in flat_blocks:
        nums = [n for n in _parse_yen_int(text) if n >= 10000]
        if nums:
            matched_amounts.append(max(nums))
    return matched_amounts, mode


def _extract_table_snapshot(page) -> list[dict[str, Any]]:
    return page.evaluate(
        """
() => {
  const tables = Array.from(document.querySelectorAll("table"));
  return tables.map((table) => {
    const headerCells = Array.from(table.querySelectorAll("th"));
    const headers = headerCells.map((h) => (h.innerText || "").trim()).filter(Boolean);
    const rows = Array.from(table.querySelectorAll("tr")).map((tr) =>
      Array.from(tr.querySelectorAll("th,td")).map((cell) => (cell.innerText || "").replace(/\\s+/g, " ").trim())
    ).filter((r) => r.length > 0);
    return { headers, rows };
  });
}
"""
    )


def _extract_holdings_summary_rows(page) -> list[dict[str, str]]:
    """
    「預り資産（保有資産評価合計）」のテーブルを想定して行データを抜く。
    返り値: [{category, eval, pl}, ...]
    """
    return page.evaluate(
        """
() => {
  const out = [];
  const tables = Array.from(document.querySelectorAll("table"));
  for (const table of tables) {
    const allText = (table.innerText || "");
    if (!allText.includes("商品分類") || !allText.includes("評価額")) continue;
    const rows = Array.from(table.querySelectorAll("tr"));
    for (const tr of rows) {
      const cells = Array.from(tr.querySelectorAll("th,td")).map(c => (c.innerText||"").replace(/\\s+/g," ").trim());
      if (cells.length < 2) continue;
      // 期待: [商品分類, 評価額, 評価損益] だが崩れる場合もある
      const category = cells[0] || "";
      const evalv = cells[1] || "";
      const plv = cells[2] || "";
      if (!category) continue;
      // 合計行なども含めて返す（判定はPython側）
      out.push({category, eval: evalv, pl: plv});
    }
  }
  return out;
}
"""
    )


def _parse_yen_signed(text: str) -> int | None:
    """
    ' +148,113円' / '- 1,234円' / '0円' などを int に。
    """
    s = (text or "").strip()
    if not s:
        return None
    sign = -1 if s.startswith("-") else 1
    nums = _parse_yen_int(s)
    if not nums:
        # 0円, -- など
        if "0" in s:
            return 0
        return None
    return sign * nums[0]


def _pick_eval_and_pl(rows: list[dict[str, str]], target_category: str) -> tuple[int | None, int | None, str]:
    """
    rows から target_category を含む行を優先して (評価額, 評価損益, category) を返す。
    見つからなければ合計行を探す。
    """
    needle = (target_category or "").strip()
    candidates = rows
    if needle:
        candidates = [r for r in rows if needle in (r.get("category") or "")]
    if not candidates:
        candidates = [r for r in rows if "合計" in (r.get("category") or "")]
    for r in candidates:
        ev = _parse_yen_signed(r.get("eval") or "")
        pl = _parse_yen_signed(r.get("pl") or "")
        if ev is not None:
            return ev, (pl if pl is not None else 0), (r.get("category") or "")
    return None, None, ""

def _click_bond_navigation(page) -> bool:
    nav_selector = os.environ.get("AKATSUKI_BOND_NAV_SELECTOR", "").strip()
    if nav_selector:
        if page.locator(nav_selector).count() > 0:
            page.locator(nav_selector).first.click()
            return True

    link_text = os.environ.get("AKATSUKI_BOND_LINK_TEXT", "債券").strip()
    candidates = [
        f"a:has-text('{link_text}')",
        f"button:has-text('{link_text}')",
        f"[role='link']:has-text('{link_text}')",
    ]
    for sel in candidates:
        loc = page.locator(sel)
        if loc.count() > 0:
            loc.first.click()
            return True
    return False


def otp_min_internal_date_ms(sent_ms: int, *, clicked_send: bool) -> int:
    """認証コードメールとして受け付ける最小の受信時刻。

    今回「送信」を押したなら、その少し前（時計ずれ 5 秒）以降だけ。直前の試行のメールは拾わない。
    すでに入力画面だった（送信済みで開いた）ときだけ、従来どおり 60 秒さかのぼる。
    """
    return sent_ms - (5_000 if clicked_send else 60_000)


def _maybe_complete_email_otp(page) -> None:
    """ログイン後のメール認証（送信→Gmail OTP→入力）。コードはチャットに出さない。"""
    body = ""
    try:
        body = page.inner_text("body")
    except Exception:
        return
    if "メール認証" not in (page.title() or "") and "認証コード" not in body:
        return

    if "ロックしました" in body or "WPIE020291" in body:
        raise RuntimeError("あかつき証券: メール認証の試行過多により認証コードが一時ロックされています。解除までしばらくお待ちください。(WPIE020291)")

    # すでに認証コード入力欄がある場合は送信済み（ステップ2）
    otp_input = page.locator("input[name='mailOtp'], input[placeholder*='認証コード']")
    sent_ms = int(time.time() * 1000)
    clicked_send = False
    if otp_input.count() == 0:
        send = page.locator("button:has-text('送信'), button[value*='Send' i]")
        if send.count() > 0:
            sent_ms = int(time.time() * 1000)
            send.first.click()
            clicked_send = True
            page.wait_for_load_state("domcontentloaded")
            page.wait_for_timeout(2000)
            body_after = ""
            try:
                body_after = page.inner_text("body")
            except Exception:
                pass
            if "ロックしました" in body_after or "WPIE020291" in body_after:
                raise RuntimeError("あかつき証券: メール認証の試行過多により認証コードが一時ロックされています。解除までしばらくお待ちください。(WPIE020291)")

    to_email = (
        os.environ.get("AKATSUKI_OTP_GMAIL")
        or os.environ.get("PERSONAL_EMAIL")
        or "m19m.hrts83@gmail.com"
    ).strip()
    prev_q = os.environ.get("SOLAR_LOAN_OTP_GMAIL_QUERY")
    os.environ["SOLAR_LOAN_OTP_GMAIL_QUERY"] = (
        os.environ.get("AKATSUKI_OTP_GMAIL_QUERY")
        or f'to:{to_email} (あかつき OR starmf OR 認証コード) newer_than:1d'
    )
    # 2026-11-10: 直前の試行で届いた古い認証コードを拾って弾かれていた（数分おきの再実行で必ず失敗）。
    # 共通ポーラは既定で 180 秒さかのぼるため、ここで「今回の送信より後のメールだけ」に絞る。
    prev_skew = os.environ.get("SOLAR_LOAN_OTP_GMAIL_CLOCK_SKEW_MS")
    os.environ["SOLAR_LOAN_OTP_GMAIL_CLOCK_SKEW_MS"] = (
        os.environ.get("AKATSUKI_OTP_CLOCK_SKEW_MS") or "0"
    )
    try:
        from solar_gmail_otp import poll_solar_otp_from_gmail

        code = poll_solar_otp_from_gmail(
            to_email=to_email,
            min_internal_date_ms=otp_min_internal_date_ms(sent_ms, clicked_send=clicked_send),
            max_wait_s=180,
        )
    finally:
        if prev_skew is None:
            os.environ.pop("SOLAR_LOAN_OTP_GMAIL_CLOCK_SKEW_MS", None)
        else:
            os.environ["SOLAR_LOAN_OTP_GMAIL_CLOCK_SKEW_MS"] = prev_skew
        if prev_q is None:
            os.environ.pop("SOLAR_LOAN_OTP_GMAIL_QUERY", None)
        else:
            os.environ["SOLAR_LOAN_OTP_GMAIL_QUERY"] = prev_q

    box = page.locator(
        "input[name='mailOtp'], input[name*='otp' i], input[name*='code' i], input[name*='auth' i], "
        "input[type='tel'], input[type='text'], input[inputmode='numeric']"
    )
    if box.count() == 0:
        raise RuntimeError("メール認証の入力欄が見つかりません")
    box.first.fill(code)
    try:
        box.first.dispatch_event("input")
        box.first.dispatch_event("change")
    except Exception:
        pass

    go = page.locator(
        "button[value='buttonAccept'], button:has-text('認証'), button.btn-proceed"
    )
    if go.count() == 0:
        raise RuntimeError("メール認証の送信ボタンが見つかりません")
    go.first.click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1500)
    try:
        still_otp = "認証コード入力" in (page.title() or "") or "認証コード入力" in page.inner_text("body")
    except Exception:
        still_otp = False
    if still_otp:
        raise RuntimeError("あかつき証券: メール認証コードが通りませんでした（古いコードの可能性。数分おいて再実行）")


def fetch_bond_balance(
    *,
    headless: bool,
    timeout_ms: int,
    save_debug: bool,
    allow_bond_nav_skip: bool,
    env_file: Path,
) -> BalanceResult:
    _load_env_file(env_file)

    branch_code = os.environ.get("AKATSUKI_BRANCH_CODE", "").strip()
    account_no = os.environ.get("AKATSUKI_ACCOUNT_NUMBER", "").strip()
    login_pass = os.environ.get("AKATSUKI_LOGIN_PASSWORD", "").strip()
    login_url = os.environ.get("AKATSUKI_LOGIN_URL", DEFAULT_LOGIN_URL).strip()
    bond_page_url = os.environ.get("AKATSUKI_BOND_PAGE_URL", "").strip()
    target_category = os.environ.get("AKATSUKI_TARGET_CATEGORY", "外国債券").strip()

    missing = [k for k, v in {
        "AKATSUKI_BRANCH_CODE": branch_code,
        "AKATSUKI_ACCOUNT_NUMBER": account_no,
        "AKATSUKI_LOGIN_PASSWORD": login_pass,
    }.items() if not v]
    if missing:
        raise RuntimeError(f"必須環境変数が不足しています: {', '.join(missing)}")

    amounts: list[int] = []
    mode = ""
    total = 0
    pl: int | None = None
    picked_cat = ""
    detail: dict[str, Any] = {}
    source_url = ""
    deposit_jpy: int | None = None
    deposits: list[dict[str, Any]] = []
    still_login = False

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(
            locale="ja-JP",
            storage_state=str(DEFAULT_STORAGE_STATE) if DEFAULT_STORAGE_STATE.exists() else None,
        )
        page = context.new_page()
        page.set_default_timeout(timeout_ms)
        page.goto(login_url, wait_until="domcontentloaded")

        page.locator("#branchNo").fill(branch_code)
        page.locator("#accountNo").fill(account_no)
        page.locator("#passwd1").fill(login_pass)
        page.locator("button[type='submit'][name='_ActionID']").click()
        page.wait_for_load_state("networkidle")
        _maybe_complete_email_otp(page)

        if bond_page_url:
            target = bond_page_url
            if not re.match(r"^https?://", target):
                target = urljoin(page.url, target)
            page.goto(target, wait_until="domcontentloaded")
            page.wait_for_load_state("networkidle")
        elif not allow_bond_nav_skip:
            moved = _click_bond_navigation(page)
            if moved:
                page.wait_for_load_state("networkidle")

        # まず「預り資産」形式のテーブルを狙って抽出（外国債券の評価額など）
        summary_rows = _extract_holdings_summary_rows(page)
        ev, pl, picked_cat = _pick_eval_and_pl(summary_rows, target_category)
        detail = _extract_bond_detail_meta(page)
        if detail.get("pl_jpy") is not None and (
            pl is None or (pl == 0 and detail["pl_jpy"] != 0)
        ):
            pl = int(detail["pl_jpy"])
        if ev is not None:
            amounts = [ev]
            mode = f"holdings-summary:{picked_cat or target_category}"
            total = ev
        else:
            # テーブルフォールバックの評価額は holdings summary の P/L と対応しないため、
            # summary 試行で得た pl / category は使わない（将来 _pick_eval_and_pl が変わっても安全）
            pl = detail.get("pl_jpy")
            if pl is not None:
                pl = int(pl)
            picked_cat = ""
            tables = _extract_table_snapshot(page)
            amounts, mode = _extract_amounts_from_tables(tables)
            total = sum(amounts)
            if detail.get("detail_value_jpy"):
                total = int(detail["detail_value_jpy"])
                amounts = [total]
                mode = "bond-detail-value"

        # 預り金は付け足しの情報。読めなくても債券の取得は続ける
        try:
            deposit_jpy, deposits = parse_deposits(summary_rows, _extract_deposit_rows(page))
        except Exception as exc:
            print(f"# 預り金を読めませんでした: {type(exc).__name__}", file=sys.stderr)
        if not amounts:
            still_login = page.locator("#passwd1").count() > 0

        if save_debug:
            DEFAULT_DEBUG_DIR.mkdir(parents=True, exist_ok=True)
            html_path = DEFAULT_DEBUG_DIR / "akatsuki_last_page.html"
            png_path = DEFAULT_DEBUG_DIR / "akatsuki_last_page.png"
            html_path.write_text(page.content(), encoding="utf-8")
            page.screenshot(path=str(png_path), full_page=True)

        context.storage_state(path=str(DEFAULT_STORAGE_STATE))
        source_url = page.url
        browser.close()

    if not amounts and still_login:
        raise RuntimeError("あかつき証券: ログインできていません（ログイン画面のまま）。資格情報を確認してから再実行")
    if not amounts:
        raise RuntimeError(
            "債券金額を抽出できませんでした。AKATSUKI_BOND_PAGE_URL / AKATSUKI_BOND_NAV_SELECTOR / "
            "AKATSUKI_BOND_LINK_TEXT を見直し、debug/akatsuki_last_page.html を確認してください。"
        )

    cost = _resolve_cost_jpy(total, pl, detail.get("cost_jpy"))

    return BalanceResult(
        total_jpy=total,
        amount_rows=amounts,
        source_url=source_url,
        parser_mode=mode,
        category=picked_cat or "",
        pl_jpy=pl,
        cost_jpy=cost,
        coupon_pct=detail.get("coupon_pct"),
        face_usd=detail.get("face_usd"),
        fx_jpy_per_usd=detail.get("fx_jpy_per_usd"),
        deposit_jpy=deposit_jpy,
        deposits=deposits,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="あかつき証券の債券残高合計を取得")
    parser.add_argument("--headless", action="store_true", help="ヘッドレスで実行する")
    parser.add_argument("--timeout-ms", type=int, default=45000, help="Playwright タイムアウト（ms）")
    parser.add_argument(
        "--env-file",
        default=str(DEFAULT_ENV_PATH),
        help="環境変数ファイル（既定: finance/.env.akatsuki）",
    )
    parser.add_argument("--save-debug", action="store_true", help="最終ページのHTML/PNGを保存する")
    parser.add_argument(
        "--allow-bond-nav-skip",
        action="store_true",
        help="ログイン後の債券ページ遷移をスキップ（既に対象ページに遷移する場合）",
    )
    parser.add_argument("--json", action="store_true", help="JSONで結果を出力する")
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    try:
        result = fetch_bond_balance(
            headless=args.headless,
            timeout_ms=args.timeout_ms,
            save_debug=args.save_debug,
            allow_bond_nav_skip=args.allow_bond_nav_skip,
            env_file=Path(args.env_file).expanduser(),
        )
    except PlaywrightTimeoutError as exc:
        print(f"タイムアウト: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"取得失敗: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(
            json.dumps(
                {
                    "total_jpy": result.total_jpy,
                    "amount_rows": result.amount_rows,
                    "source_url": result.source_url,
                    "parser_mode": result.parser_mode,
                    "pl_jpy": result.pl_jpy,
                    "cost_jpy": result.cost_jpy,
                    "coupon_pct": result.coupon_pct,
                    "face_usd": result.face_usd,
                    "fx_jpy_per_usd": result.fx_jpy_per_usd,
                    "category": result.category,
                    "deposit_jpy": result.deposit_jpy,
                    "deposits": result.deposits,
                },
                ensure_ascii=False,
            )
        )
    else:
        print(f"債券残高合計: {result.total_jpy:,}円")
        if result.cost_jpy is not None:
            print(f"取得金額: {result.cost_jpy:,}円")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
