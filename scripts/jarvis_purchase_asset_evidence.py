#!/usr/bin/env python3
"""購入時・金融資産／借入残債の提出用スクショ収集（汎用）。

何をする:
  不動産購入・融資・業者提出向けに、次の画面を撮って1つのフォルダにまとめる。
  - loan      借入残高トラッカーの書き出し JSON（loans.json）を表に描いて PNG にする（ログインなし）
  - paypay / sbi_net             銀行の残高画面（ログイン→スクショだけ。振込・取引には進まない）
  - axa / sony / prudential      保険の積立金・解約返戻金の画面
  - sbi_sec / bloomo             証券の残高画面
  - akatsuki                     外国債の残高画面
  各取得器は既存の残高取得スクリプト（scripts/ と 215_kamiooya/C1_cursor/finance/）を呼ぶ。
  対外送信・削除・送金はこのスクリプトの範囲外（送るのは了承後に yoritoori 側で）。
  ログインを伴う取得器は --executor jarvis|orca の時だけ動く（それ以外は skip と記録）。

入力:
  --only          撮るステップ（カンマ区切り。all で全部）
  --loans-json    借入残高トラッカーの書き出し JSON（省略時は下の設定順で決める）
  --out           出力フォルダ（git 管理下は不可。省略時は下の設定順で決める）
  --headless      ブラウザを画面なしで動かす（省略時は従来どおり画面あり）
  --executor / --run-id / --retry-run / --dry-run  実行の記録（jarvis_asset_618_runtime）用

出力（--out の中）:
  05_借入残債_*.png・10_銀行_*.png・20_保険_*.png・30/31_証券_*.png・40_外国債_*.png
  _提出用一覧.txt（取得候補とスキップの一覧）・_capture_summary.json・_capture_receipts.json・
  _asset618_run.json・_skip_内部用/（送付しない物の置き場）

設定（値はリポに書かない。見本は config/personal.example.env、本物は <リポ>/.env.jarvis_private）:
  LOAN_TRACKER_JSON_PATH          loans.json の置き場。無ければ JARVIS_ONEDRIVE_ROOT の
                                  240_融資/loan_tracker_export/loans.json、それも無ければ
                                  $HOME/Library/CloudStorage/OneDrive-個人用/ の同じ場所（従来どおり）。
  PURCHASE_ASSET_EVIDENCE_OUT     --out の既定。無ければ $HOME/Library/Logs/jarvis_portfolio/
                                  asset618-capture/latest（従来どおり）。
  PURCHASE_ASSET_EVIDENCE_HEADLESS  1/true/yes で --headless と同じ。無ければ画面あり（従来どおり）。
  各金融機関のログイン情報（PAYPAY_* / SBI_NET_* など）は各取得器が環境変数から読む。
  このスクリプトは .env.jarvis_private を jarvis_portfolio_weekly.load_private_env で読み込むだけで、
  値を表示・保存しない。

画面（ブラウザ）:
  loan は常に画面なし。他の取得器は既定で画面ありのブラウザを開く（従来どおり）。
  --headless（または PURCHASE_ASSET_EVIDENCE_HEADLESS=1）で各取得器に headless を渡す。
  金融機関によっては画面なしだとログインを拒む・追加認証になることがあり、その時は error と記録される
  （古い画像で代用はしない）。追加認証（確認コード）を手で入れる時は画面ありで動かす。

実行例:
  cd <リポ>
  "$JARVIS_PYTHON_MAC" scripts/jarvis_purchase_asset_evidence.py --dry-run --only loan
  "$JARVIS_PYTHON_MAC" scripts/jarvis_purchase_asset_evidence.py \\
    --out '<提出フォルダ>/3.送信添付/YYYY-MM-DD_金融資産スクショ' --only all --executor jarvis
  （JARVIS_PYTHON_MAC は Playwright が入った Python。無ければ python3）

スキル: .cursor/skills/purchase-asset-evidence/SKILL.md ／ スラッシュ: /purchase-asset-evidence
テスト: python -m unittest scripts/tests/test_purchase_asset_evidence.py（ブラウザ・金融機関に触れない）
秘密はチャットに出さない。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import hashlib
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Mapping, Optional

LOANS_JSON_ENV = "LOAN_TRACKER_JSON_PATH"
ONEDRIVE_ROOT_ENV = "JARVIS_ONEDRIVE_ROOT"
OUT_ENV = "PURCHASE_ASSET_EVIDENCE_OUT"
HEADLESS_ENV = "PURCHASE_ASSET_EVIDENCE_HEADLESS"
ONEDRIVE_REL_DEFAULT = Path("Library/CloudStorage/OneDrive-個人用")
LOANS_JSON_REL = Path("240_融資/loan_tracker_export/loans.json")
OUT_REL_DEFAULT = Path("Library/Logs/jarvis_portfolio/asset618-capture/latest")
_TRUE = ("1", "true", "yes", "on")


def _env(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def resolve_loans_json(env: Optional[Mapping[str, str]] = None, home: Optional[Path] = None) -> Path:
    """loans.json: LOAN_TRACKER_JSON_PATH → JARVIS_ONEDRIVE_ROOT/240_融資/… → $HOME の OneDrive（従来）。"""
    e = _env(env)
    val = (e.get(LOANS_JSON_ENV) or "").strip()
    if val:
        return Path(val).expanduser()
    root = (e.get(ONEDRIVE_ROOT_ENV) or "").strip()
    base = Path(root).expanduser() if root else (home or Path.home()) / ONEDRIVE_REL_DEFAULT
    return base / LOANS_JSON_REL


def resolve_out_default(env: Optional[Mapping[str, str]] = None, home: Optional[Path] = None) -> Path:
    val = (_env(env).get(OUT_ENV) or "").strip()
    return Path(val).expanduser() if val else (home or Path.home()) / OUT_REL_DEFAULT


def resolve_headless(flag: bool = False, env: Optional[Mapping[str, str]] = None) -> bool:
    """--headless か PURCHASE_ASSET_EVIDENCE_HEADLESS=1 で画面なし。既定は画面あり（従来どおり）。"""
    return bool(flag) or (_env(env).get(HEADLESS_ENV) or "").strip().lower() in _TRUE


OUT: Path = Path(".")
LOANS_JSON: Path = resolve_loans_json()
HEADLESS: bool = False
REPO = Path(__file__).resolve().parents[1]
FINANCE = REPO / "215_kamiooya/C1_cursor/finance"
sys.path.insert(0, str(FINANCE))
sys.path.insert(0, str(REPO / "scripts"))

RESULTS: list[dict] = []
CAPTURE_STARTED: str = ""
STEP_KEYS = (
    "loan",
    "paypay",
    "sbi_net",
    "axa",
    "sbi_sec",
    "bloomo",
    "akatsuki",
    "sony",
    "prudential",
)


def log(status: str, name: str, path: str = "", note: str = "", *, fresh_screen: bool = False) -> None:
    row = {"status": status, "name": name, "path": path, "note": note, "fresh_screen": fresh_screen}
    RESULTS.append(row)
    print(f"[{status}] {name}")


def shot_loan_tracker_from_json() -> None:
    """Render loans.json (loan-tracker export) to a printable HTML → PNG."""
    from playwright.sync_api import sync_playwright

    data = json.loads(LOANS_JSON.read_text(encoding="utf-8"))
    html = render_loan_html(data, LOANS_JSON.name, date.today().isoformat())
    tmp = OUT / "_loan_tracker_view.html"
    tmp.write_text(html, encoding="utf-8")
    dest = OUT / "05_借入残債_残高トラッカー.png"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1200, "height": 900})
        page.goto(tmp.as_uri())
        page.screenshot(path=str(dest), full_page=True)
        browser.close()
    log("reference", "loan_tracker", str(dest), "derived_export_not_institution_screen")


def render_loan_html(data: dict, source_name: str, today: str) -> str:
    """loans.json の中身を印刷用の表 HTML にする（ブラウザなしで試せるよう分けてある）。"""
    loans = data.get("loans") or []
    updated = data.get("updatedAt") or ""
    total = sum(int(L.get("balance") or 0) for L in loans)
    rows = []
    for L in loans:
        bal = int(L.get("balance") or 0)
        rows.append(
            "<tr>"
            f"<td>{L.get('name') or L.get('id') or ''}</td>"
            f"<td>{L.get('lender') or ''}</td>"
            f"<td>{L.get('borrower') or ''}</td>"
            f"<td style='text-align:right'>{bal:,}</td>"
            f"<td style='text-align:right'>{int(L.get('monthlyPayment') or 0):,}</td>"
            f"<td>{L.get('rate') or ''}</td>"
            "</tr>"
        )
    html = f"""<!doctype html><html lang=ja><head><meta charset=utf-8>
<title>借入残高一覧（残高チェッカー／イマザン）</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,'Hiragino Sans',sans-serif;margin:32px;color:#222}}
h1{{font-size:22px;margin:0 0 8px}}
.meta{{color:#555;margin-bottom:20px;font-size:13px}}
table{{border-collapse:collapse;width:100%;font-size:13px}}
th,td{{border:1px solid #ccc;padding:8px 10px}}
th{{background:#f5f0e8;text-align:left}}
.total{{font-size:18px;font-weight:700;margin-top:16px}}
.badge{{display:inline-block;background:#6b4f2a;color:#fff;padding:4px 10px;border-radius:4px;font-size:12px}}
</style></head><body>
<span class=badge>借入残高トラッカー（イマザン）データ</span>
<h1>きょう時点の借入残高一覧</h1>
<div class=meta>出典: loan-tracker / imazan エクスポート（{source_name}）<br>
as-of / updatedAt: {updated}<br>出力日: {today} / 件数: {len(loans)}</div>
<table>
<thead><tr><th>名称</th><th>金融機関</th><th>名義</th><th>残高（円）</th><th>月返済</th><th>金利</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
</table>
<div class=total>合計残高: {total:,} 円</div>
</body></html>"""
    return html


def capture_paypay() -> None:
    from playwright.sync_api import sync_playwright
    import jarvis_paypay_bank_transfer as pp_mod

    store = os.environ["PAYPAY_STORE_NO"]
    acct = os.environ["PAYPAY_ACCOUNT_NO"]
    pw = os.environ["PAYPAY_PASSWORD"]
    dest = OUT / "10_銀行_PayPay銀行_残高.png"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=HEADLESS)
        context = browser.new_context(locale="ja-JP")
        page = context.new_page()
        page = pp_mod.login_with_retry(page, store, acct, pw)
        pp_mod.dismiss_privacy_modal(page)
        time.sleep(2)
        page.screenshot(path=str(dest), full_page=True)
        browser.close()
    log("candidate", "paypay", str(dest), fresh_screen=True)


def capture_sbi_net() -> None:
    from playwright.sync_api import sync_playwright
    import jarvis_sbi_net_transfer as sbi

    user = os.environ["SBI_NET_USER"]
    pw = os.environ["SBI_NET_LOGIN_PASSWORD"]
    dest = OUT / "10_銀行_ドコモSMTB_NEOBANK_残高.png"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=HEADLESS)
        page = browser.new_context(locale="ja-JP").new_page()
        # reuse login helpers if present
        if hasattr(sbi, "_fill_login"):
            # open login URL from module constants if any
            url = getattr(sbi, "LOGIN_URL", None) or getattr(sbi, "HOME_URL", None)
            if not url:
                url = "https://www.netbk.co.jp/contents/pages/wpl010101/i010101CT/DI01010200"
            page.goto(url, wait_until="domcontentloaded")
            time.sleep(2)
            sbi._fill_login(page, user, pw)
            # click login
            for sel in (
                "button:has-text('ログイン')",
                "input[type=submit]",
                "a:has-text('ログイン')",
            ):
                loc = page.locator(sel).first
                if loc.count():
                    try:
                        loc.click(timeout=3000)
                        break
                    except Exception:
                        pass
            time.sleep(5)
            page.screenshot(path=str(dest), full_page=True)
        else:
            raise RuntimeError("sbi login helper missing")
        browser.close()
    log("candidate", "sbi_net", str(dest), fresh_screen=True)


def failure_reason(exc: BaseException) -> str:
    """撮影失敗の安全な理由コード。例外の本文（URL・入力値を含み得る）は載せず、種類だけを残す。"""
    from jarvis_asset_618_runtime import Blocked
    if isinstance(exc, Blocked):
        return f"capture_failed:{exc}"
    if isinstance(exc, KeyError):
        return "capture_failed:missing_env_credential"
    text = str(exc)
    if "メンテナンス" in text or "サービス停止" in text:
        return "capture_failed:site_maintenance"
    if "ログインを拒否" in text:
        return "capture_failed:login_rejected"
    if "OTP" in text:
        return "capture_failed:otp_not_completed"
    return f"capture_failed:{type(exc).__name__}"


def _copy_fresh(src: Path, dest: Path, name: str) -> None:
    from jarvis_asset_618_runtime import timestamp, Blocked
    if not src.is_file() or src.is_symlink() or datetime.fromtimestamp(src.stat().st_mtime, timezone.utc) < timestamp(CAPTURE_STARTED):
        raise Blocked('fresh_debug_image_missing')
    shutil.copy2(src, dest)
    log('candidate', name, str(dest), 'identity_and_date_review_required', fresh_screen=True)


def collector_argv(script: Path, extra: Optional[list[str]] = None, headless: Optional[bool] = None) -> list[str]:
    """子プロセスの取得器へ渡す引数。headless の時だけ --headless を足す（既定は従来と同じ）。"""
    hl = HEADLESS if headless is None else headless
    return [sys.executable, str(script), '--save-debug', '--json', *(['--headless'] if hl else []), *(extra or [])]


def _run_collector(script: Path, extra: Optional[list[str]] = None) -> dict:
    from jarvis_asset_618_runtime import Blocked
    result = subprocess.run(collector_argv(script, extra),
                            cwd=str(script.parent), env=os.environ.copy(), capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        if any(h in (result.stderr or '') for h in ('サービス停止中', 'メンテナンス')):
            raise Blocked('collector_site_maintenance_no_old_image_fallback')
        raise Blocked('collector_failed_no_old_image_fallback')
    try:
        data = json.loads(result.stdout)
        if not isinstance(data, dict) or data.get('status') in ('error','skipped') or data.get('value_jpy') is None:
            raise ValueError()
        return data
    except (ValueError,TypeError):
        raise Blocked('collector_did_not_confirm_value') from None


def capture_axa() -> None:
    import jarvis_axa_balance as axa
    axa.fetch_axa_balance(headless=HEADLESS, timeout_ms=60000, save_debug=True)
    _copy_fresh(axa.DEBUG_DIR / 'axa_last_page.png', OUT / '20_保険_アクサ生命_積立金.png', 'axa')


def capture_sbi_sec() -> None:
    import jarvis_sbi_index_balance as sbi
    sbi.fetch_sbi_balance(headless=HEADLESS, timeout_ms=60000, save_debug=True)
    _copy_fresh(sbi.DEBUG_DIR / 'sbi_last_page.png', OUT / '30_証券_SBIインデックス_残高.png', 'sbi_sec')


def capture_bloomo_mf() -> None:
    _run_collector(REPO / 'scripts/jarvis_mf_bloomo_balance.py')
    _copy_fresh(REPO / '.jarvis_state/mf_bloomo_debug/bloomo_ok.png', OUT / '31_証券_Bloomo_評価.png', 'bloomo')


def capture_akatsuki() -> None:
    import akatsuki_bond_balance as ak
    ak.fetch_bond_balance(headless=HEADLESS,timeout_ms=60000,save_debug=True,
                          allow_bond_nav_skip=False,env_file=FINANCE / '.env.akatsuki')
    _copy_fresh(ak.DEFAULT_DEBUG_DIR / 'akatsuki_last_page.png', OUT / '40_外国債_あかつき_残高.png', 'akatsuki')


def _copy_contract_candidates(prefix: str, pattern: str) -> None:
    from jarvis_asset_618_runtime import Blocked, timestamp
    from jarvis_asset_618_runtime import ROOT
    roots = [FINANCE/'debug', ROOT/'debug']
    found = {p.resolve() for root in roots for p in root.glob(pattern)
             if p.is_file() and not p.is_symlink() and datetime.fromtimestamp(p.stat().st_mtime,timezone.utc) >= timestamp(CAPTURE_STARTED)}
    if not found:
        raise Blocked('fresh_contract_capture_missing')
    for src in sorted(found):
        key=hashlib.sha256(src.name.encode()).hexdigest()[:12]
        _copy_fresh(src, OUT/f'20_保険_{prefix}_{key}.png', f'{prefix}_{key}')


def capture_sony() -> None:
    _run_collector(FINANCE/'sony_life_surrender_value.py')
    _copy_contract_candidates('sony','sony_life_last_page_account*_row*.png')


def capture_prudential() -> None:
    _run_collector(FINANCE/'prudential_life_surrender_value.py',['--no-fetch-otp-gmail'])
    _copy_contract_candidates('prudential','prudential_life_last_page_account*.png')


def _write_inventory() -> None:
    lines = [
        f"提出用スクショ一覧（{date.today().isoformat()}）",
        "",
        "取得候補（正常証拠の確定前。契約・基準日の確認が必要）:",
    ]
    skips: list[str] = []
    for row in RESULTS:
        line = f"- [{row['status']}] {row['name']}: {row.get('path') or '-'} {row.get('note') or ''}".rstrip()
        if row["status"] in ("skip", "error"):
            skips.append(line)
        else:
            lines.append(line)
    if skips:
        lines += ["", "スキップ／エラー（送付対象外・_skip_内部用へ移すこと）:", *skips]
    (OUT / "_提出用一覧.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


# 金融機関ログインを伴う6取得器は Jarvis・Orca が実行者（保険・証券は 2026-12-02、銀行の残高取得も 2026-12-02 決定・item210）。
# 銀行 paypay・sbi_net も残高の読取と画面撮影だけ（ログイン→スクショ。振込・取引・設定変更・確認コード入力へ進む経路は無い）。
# 送金・IB の操作は人（617 の線）で、本ファイルでは行わない。
LOGIN_COLLECTOR_KEYS = frozenset({'paypay', 'sbi_net', 'axa', 'akatsuki', 'sony', 'prudential'})
LOGIN_COLLECTOR_EXECUTORS = frozenset({'jarvis', 'orca'})


def collector_allowed(key: str, executor: str) -> bool:
    if key in LOGIN_COLLECTOR_KEYS:
        return executor in LOGIN_COLLECTOR_EXECUTORS
    return True


def _collect_main(args, run) -> int:
    global OUT, LOANS_JSON, CAPTURE_STARTED, HEADLESS
    RESULTS.clear()
    artifacts = []
    OUT = Path(args.out).expanduser().resolve()
    if any((parent / ".git").exists() for parent in (OUT, *OUT.parents)):
        raise ValueError("capture_output_must_be_outside_git")
    OUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    (OUT / "_skip_内部用").mkdir(exist_ok=True)
    LOANS_JSON = Path(args.loans_json).expanduser() if getattr(args, 'loans_json', None) else resolve_loans_json()
    HEADLESS = resolve_headless(getattr(args, 'headless', False))

    steps = {
        "loan": shot_loan_tracker_from_json,
        "paypay": capture_paypay,
        "sbi_net": capture_sbi_net,
        "axa": capture_axa,
        "sbi_sec": capture_sbi_sec,
        "bloomo": capture_bloomo_mf,
        "akatsuki": capture_akatsuki,
        "sony": capture_sony,
        "prudential": capture_prudential,
    }
    order = run.allowed
    for key in order:
        if key not in steps:
            log("error", key, "", "unknown step")
            continue
        before = len(RESULTS)
        CAPTURE_STARTED = datetime.now(timezone.utc).isoformat()
        if not collector_allowed(key, getattr(args,'executor','codex')):
            log('skip',key,'','jarvis_or_orca_only_login_collector')
            run.data['results'][key] = 'skipped'
            run.persist()
            continue
        try:
            steps[key]()
        except Exception as exc:
            log("error", key, "", failure_reason(exc))
        rows = RESULTS[before:]
        from jarvis_asset_618_evidence import capture_receipt
        finished = datetime.now(timezone.utc).isoformat()
        for row in rows:
            if row.get('path') and row.get('status') in ('ok','candidate','reference'):
                try:
                    artifact = capture_receipt(Path(row['path']), run_id=run.data['run_id'], step=key,
                        started_at=CAPTURE_STARTED, finished_at=finished, fresh_screen=row.get('fresh_screen') is True)
                    row['artifact_index'] = len(artifacts)
                    artifacts.append(artifact)
                except Exception:
                    row['status'] = 'error'
                    row['note'] = 'capture_receipt_invalid'
        statuses = {r.get("status") for r in rows}
        # Existing legacy capture can copy old debug images or create transfer notes.
        # Candidates remain references until their identity/date review and Storage readback pass.
        status = "error" if "error" in statuses else "skipped" if "skip" in statuses or "skipped" in statuses else "reference"
        run.data["results"][key] = status
        run.persist()

    from jarvis_asset_618_runtime import current_metadata, atomic_json
    atomic_json(OUT / "_capture_receipts.json", {"artifacts": artifacts})
    (OUT / "_asset618_run.json").write_text(json.dumps(current_metadata(), ensure_ascii=False, indent=2), encoding="utf-8")
    summary = OUT / "_capture_summary.json"
    summary.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_inventory()
    print("SUMMARY", summary)
    ok = sum(1 for r in RESULTS if r["status"] == "ok")
    print(f"done ok={ok} total_rows={len(RESULTS)} out={OUT}")
    return 1 if any(v == "error" for v in run.data["results"].values()) else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="購入時・金融資産／残債エビデンス収集")
    ap.add_argument(
        "--out",
        default=None,
        help=f"出力ディレクトリ（…/3.送信添付/YYYY-MM-DD_金融資産スクショ）。省略時は {OUT_ENV}、"
             "無ければ $HOME/Library/Logs/jarvis_portfolio/asset618-capture/latest",
    )
    ap.add_argument(
        "--only",
        default="all",
        help=f"カンマ区切りステップ。all または {','.join(STEP_KEYS)}",
    )
    ap.add_argument(
        "--loans-json",
        default=None,
        help=f"loan-tracker エクスポート JSON。省略時は {LOANS_JSON_ENV} → {ONEDRIVE_ROOT_ENV} → $HOME の OneDrive",
    )
    ap.add_argument("--headless", action="store_true",
                    help=f"ブラウザを画面なしで動かす（{HEADLESS_ENV}=1 でも同じ。既定は画面あり）")
    ap.add_argument("--executor", choices=("codex","jarvis","orca","misslemon","friday"), default="codex")
    ap.add_argument("--run-id", help="Reserved UUID for an explicit once-only decision")
    ap.add_argument("--retry-run")
    ap.add_argument("--dry-run", action="store_true")
    return ap


def main() -> int:
    args = build_parser().parse_args()
    from jarvis_asset_618_runtime import Run, Busy, Blocked, retry_targets, current_metadata
    from jarvis_portfolio_weekly import load_private_env, sb_client
    try:
        if args.retry_run and args.only != 'all':
            raise Blocked('choose_one_scope')
        targets = (retry_targets(args.retry_run, 'evidence') if args.retry_run else
                   list(STEP_KEYS) if args.only == 'all' else args.only.split(','))
        if not targets or any(x not in STEP_KEYS for x in targets):
            raise Blocked('unknown_or_empty_target_scope')
        load_private_env()
        # 非公開 env を読んだ後に既定を決める（env に置いた設定も効くように）
        if args.out is None:
            args.out = str(resolve_out_default())
        if args.loans_json is None:
            args.loans_json = str(resolve_loans_json())
        client = None if args.dry_run else sb_client()
        with Run('evidence', targets, client, preview=args.dry_run, retry_of=args.retry_run, run_id=args.run_id) as run:
            if args.dry_run:
                print(json.dumps({'preview': True, 'target_ids': run.allowed, **current_metadata()}))
                return 0
            if not run.allowed:
                print('# no executable targets'); return 2
            return _collect_main(args, run)
    except (Busy, Blocked) as exc:
        print('# asset618: ' + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
