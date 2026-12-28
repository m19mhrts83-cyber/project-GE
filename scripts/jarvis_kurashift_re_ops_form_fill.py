#!/usr/bin/env python3
"""運営相談フォーム（os7）へ、案件の下書きを転記する（入力だけ・送信しない）。

何をする物か
------------
案件（Supabase の kurashift_re_deals）の summary_json.ops_form_draft にある下書きを読み、
ブラウザでフォームを開いて各欄へ入れる。確認／送信ボタンは押さない（jarvis-outbound-confirm）。
--headed --leave-open で画面を残し、本人が見直して送信する。
下書きは先に scripts/jarvis_kurashift_re_ops_form_draft.py --deal-id <uuid> --apply で作る。

使い方（例 ~/selenium_env/venv/bin/python で動かす。playwright と Chromium・pyyaml、
--deal-id の時は supabase と、案件の読み出しを借りる jarvis_kurashift_re_inquiry の google-api-python-client も要る）
------
  python scripts/jarvis_kurashift_re_ops_form_fill.py --check-config             # 設定だけ見る（ネット・ブラウザなし）
  python scripts/jarvis_kurashift_re_ops_form_fill.py --deal-id <uuid> --dry-run # 下書きを読むだけ（ブラウザなし）
  python scripts/jarvis_kurashift_re_ops_form_fill.py --deal-id <uuid>           # 画面なしで入力の下見（終わったら閉じる）
  python scripts/jarvis_kurashift_re_ops_form_fill.py --deal-id <uuid> --apply --headed --leave-open   # 本番の使い方
  python scripts/jarvis_kurashift_re_ops_form_fill.py --draft-json draft.json    # DB を使わず手元の下書きで試す
  # draft.json: {"form_url": "http://127.0.0.1:8000/", "filled": [{"id": "gas", "label": "ガス状況", "value": "都市ガス"}]}
ふだんは KURASHIFT の画面 → job re_ops_form_fill → jarvis_kurashift_job_worker.py が呼ぶ。

入力: 下書きの filled（id・label・value）。無ければ markdown の「· 項目: 値」の行
出力:
- 標準出力に項目名と文字数（値は出さない。見たい時だけ --show-values）、最後に KURASHIFT_RESULT:{JSON}
- status: filled_pending_submit＝全部入った／partial_pending_submit＝入らない欄がある（failed に項目名）／failed＝1つも入らない
- --apply の時だけ、結果（件数・入らなかった項目名）を案件の summary_json.ops_form_fill に保存する
- 終了コード: 0=1つ以上入った（--dry-run・--check-config は成功）／1=設定・下書きの誤り、1つも入らない

必要な設定（値は画面にもログにも出さない）
- JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY   案件の読み書き（--draft-json では要らない）
任意（見本は config/jarvis_kurashift_re_ops_form_fill.example.env）
- PERSONAL_NAME_FAMILY・PERSONAL_NAME_GIVEN   姓・名の欄に入れる値。無ければ下書きの姓名を分ける
- KURASHIFT_FORM_FILL_URL                     開くフォーム。無ければ下書きの form_url、
                                              それも無ければ config/kurashift_re_ops_form_1906a1a5.yaml の form_url
- KURASHIFT_FORM_FILL_PAGE_TIMEOUT_MS・_LOAD_WAIT_MS・_CLOSE_WAIT_MS   開く時の上限・開いた後・閉じる前の待ち
環境変数 → JARVIS_ENV_FILE のファイル → リポ直下の .env.jarvis_private → ~/git-repos/.env.jarvis_private の順に探す
（jarvis_personal_config）。先に source しなくても動く。

画面（headless）について
- 使うのは Playwright の Chromium（Selenium ではない。venv の名前が selenium_env なだけ）。
- 既定は画面なし。ログインも専用プロファイルも無いので、画面のロック解除は要らない。
- 画面なしの時は GET／HEAD 以外の通信を止める。下見から送信されることはない。
- 画面が要るのは最後の見直しと送信だけ（--headed --leave-open）。このフォームは入力途中を保存できず、
  ブラウザを閉じると消えるうえ、送信は本人が見て行う決まりのため、ここは画面なしに置き換えられない。
- worker 経由は KURASHIFT_FORM_FILL_MODE=headless で画面なしにできる（既定は headed）。

テスト: python -m unittest scripts/tests/test_jarvis_kurashift_re_ops_form_fill.py（ブラウザ・ネットなし）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from jarvis_personal_config import personal_value  # noqa: E402

FORM_YAML = REPO / "config" / "kurashift_re_ops_form_1906a1a5.yaml"
# 入力欄の探し方が os7 専用で、個人の情報も入れるため、他のサイトは開かない（127.0.0.1 は手元の試し用）
FORM_URL_RE = re.compile(r"https://form\.os7\.biz/\S*|http://127\.0\.0\.1(:\d+)?(/\S*)?")
SECRET_KEYS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
NAME_KEYS = ("PERSONAL_NAME_FAMILY", "PERSONAL_NAME_GIVEN")


class ConfigError(ValueError):
    """設定の誤り。文には設定名だけを入れ、値は入れない。"""


@dataclass(frozen=True)
class Settings:
    """既定値。*_ms は KURASHIFT_FORM_FILL_<大文字の名前> で変えられる。form_url が空なら下書き → YAML の順。"""

    form_url: str = ""
    page_timeout_ms: int = 90000
    load_wait_ms: int = 1500
    close_wait_ms: int = 2000


def setting(key: str) -> str:
    try:
        return personal_value(key).strip()
    except ValueError:
        raise ConfigError(f"{key} を読めません（引用符の閉じ忘れなど）") from None


def load_settings() -> Settings:
    got: dict[str, Any] = {"form_url": setting("KURASHIFT_FORM_FILL_URL")}
    if got["form_url"]:
        check_form_url(got["form_url"], "KURASHIFT_FORM_FILL_URL")
    for name in (f.name for f in fields(Settings) if f.name.endswith("_ms")):
        key = f"KURASHIFT_FORM_FILL_{name.upper()}"
        raw = setting(key)
        if not raw:
            continue
        # Playwright の timeout=0 は「無制限」なので、上限には 0 を許さない
        minimum = 1 if name.endswith("_timeout_ms") else 0
        if not re.fullmatch(r"[0-9]+", raw) or int(raw) < minimum:
            raise ConfigError(f"{key} は {minimum} 以上の整数（ミリ秒）で指定してください")
        got[name] = int(raw)
    return Settings(**got)


def check_form_url(url: str, where: str) -> str:
    if not FORM_URL_RE.fullmatch(url):
        raise ConfigError(f"{where} は https の form.os7.biz か http://127.0.0.1 だけ指定できます")
    return url


def yaml_form_url() -> str:
    import yaml

    try:
        data = yaml.safe_load(FORM_YAML.read_text(encoding="utf-8")) or {}
        url = str(data.get("form_url") or "").strip()
    except (OSError, yaml.YAMLError, AttributeError):
        url = ""
    if not url:
        raise ConfigError(f"{FORM_YAML.relative_to(REPO)} の form_url を読めません")
    return url


def resolve_form_url(draft: dict[str, Any], settings: Settings) -> str:
    if settings.form_url:
        return settings.form_url
    from_draft = str(draft.get("form_url") or "").strip()
    if from_draft:
        return check_form_url(from_draft, "下書きの form_url")
    return check_form_url(yaml_form_url(), "YAML の form_url")


def config_report(settings: Settings) -> dict[str, Any]:
    """--check-config の出力。秘密と氏名は有無だけ。"""
    return {
        **{k: "設定あり" if setting(k) else "未設定" for k in SECRET_KEYS + NAME_KEYS},
        "settings": {**asdict(settings), "form_url": settings.form_url or "下書き（無ければ YAML）の form_url"},
    }


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sb_client() -> Any:
    url, key = (setting(k) for k in SECRET_KEYS)
    if not url or not key:
        raise ConfigError("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


def _sj(deal: dict[str, Any]) -> dict[str, Any]:
    sj = deal.get("summary_json")
    return sj if isinstance(sj, dict) else {}


def load_filled(draft: Any) -> list[dict[str, str]]:
    """下書き（ops_form_draft）から、フォームに入れる項目を組み立てる。"""
    if not isinstance(draft, dict):
        raise ConfigError("ops_form_draft がありません。先に form draft --apply を実行してください")
    filled = draft.get("filled")
    out: list[dict[str, str]] = []
    if isinstance(filled, list) and filled:
        for f in filled:
            if not isinstance(f, dict):
                continue
            label = str(f.get("label") or f.get("id") or "").strip()
            value = str(f.get("value") or "").strip()
            if label and value:
                out.append(
                    {
                        "id": str(f.get("id") or ""),
                        "label": label,
                        "value": value,
                    }
                )
    if not out and draft.get("markdown"):
        for line in str(draft["markdown"]).splitlines():
            m = re.match(
                r"^\s*·\s*(?:\[[^\]]+\]\s*)?(.+?):\s*(.*)$",
                line,
            )
            if m:
                out.append({"id": "", "label": m.group(1).strip(), "value": m.group(2).strip()})
    if not out:
        raise ConfigError("転記する filled 項目が空です")
    return out


def _split_name(full: str) -> tuple[str, str]:
    """姓名を姓・名に分ける。

    PERSONAL_NAME_FAMILY / PERSONAL_NAME_GIVEN → 空白 → 設定の姓で始まればそこ
    → 「佐々木」型は3文字 → 残りは2文字姓とみなす。
    """
    family, given = (setting(k) for k in NAME_KEYS)
    if family and given:
        return family, given

    s = full.strip()
    parts = s.split(maxsplit=1)  # 全角の空白でも切れる
    if len(parts) == 2:
        return parts[0], parts[1]
    if family and s.startswith(family):
        return family, s[len(family) :]
    if len(s) >= 4 and s[1] == "々":
        return s[:3], s[3:]
    if len(s) >= 3:
        return s[:2], s[2:]
    return s, ""


def fill_page(page: Any, filled: list[dict[str, str]]) -> tuple[int, list[str]]:
    """開いた画面の各欄に入れ、（入った数, 入らなかった項目名）を返す。ボタンは押さない。"""
    ok = 0
    failed: list[str] = []
    name_item = next((x for x in filled if x.get("id") == "name"), None)
    if name_item:
        family, given = _split_name(name_item["value"])
        # os7 フォームは id=seimei1（姓）/ seimei2（名）が正
        filled_family = False
        filled_given = False
        try:
            loc1 = page.locator("#seimei1")
            if loc1.count() > 0 and family:
                loc1.first.fill(family)
                filled_family = True
                ok += 1
        except Exception:
            pass
        try:
            loc2 = page.locator("#seimei2")
            if loc2.count() > 0 and given:
                loc2.first.fill(given)
                filled_given = True
                ok += 1
        except Exception:
            pass
        if not filled_family:
            if _try_fill_by_labels(page, ["姓", "（姓）"], family):
                ok += 1
            else:
                failed.append("姓名/姓")
        if given and not filled_given:
            if _try_fill_by_labels(page, ["名", "（名）"], given):
                ok += 1
            else:
                failed.append("姓名/名")

    for item in filled:
        fid = item.get("id") or ""
        if fid == "name":
            continue
        label = item["label"]
        value = item["value"]
        needles = _label_needles(label, fid)
        if _try_fill_by_labels(page, needles, value):
            ok += 1
        else:
            failed.append(label[:40])
    return ok, failed


def build_result(ok: int, failed: list[str], notes: list[str]) -> dict[str, Any]:
    notes = list(notes)
    status = "filled_pending_submit" if ok > 0 else "failed"
    if failed:
        if ok > 0:
            status = "partial_pending_submit"
        notes.append(f"未入力: {', '.join(failed[:8])}" + ("…" if len(failed) > 8 else ""))
    return {
        "status": status,
        "filled_count": ok,
        "failed_count": len(failed),
        "failed": failed,
        "note": " / ".join(notes),
    }


def _read_only_route(route: Any) -> None:
    if route.request.method in ("GET", "HEAD"):
        route.continue_()
    else:
        route.abort()


_KEEP_BROWSER = None
_KEEP_PW = None


def fill_form(
    *,
    form_url: str,
    filled: list[dict[str, str]],
    headed: bool,
    keep_open_sec: int,
    settings: Settings,
) -> dict[str, Any]:
    """フォームを開いて入力し、結果を返す。

    headed で keep_open_sec<0 の時はブラウザを開いたまま返す（結果の行を先に出すため、待つのは main）。
    """
    from playwright.sync_api import sync_playwright

    global _KEEP_BROWSER, _KEEP_PW
    leave_open = keep_open_sec < 0 and headed
    keep = False
    browser = None
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch(headless=not headed)
        context = browser.new_context(locale="ja-JP")
        if not headed:
            context.route("**/*", _read_only_route)
        page = context.new_page()
        page.goto(form_url, wait_until="domcontentloaded", timeout=settings.page_timeout_ms)
        page.wait_for_timeout(settings.load_wait_ms)
        ok, failed = fill_page(page, filled)

        notes = ["確認・送信ボタンは押していません"]
        if leave_open:
            notes.append("ブラウザは閉じず残しています（検証用・手動で閉じてください）")
            _KEEP_BROWSER, _KEEP_PW = browser, pw
            keep = True
        elif keep_open_sec > 0 and headed:
            notes.append(f"ブラウザを{keep_open_sec}秒維持（最終確認用）")
            page.wait_for_timeout(keep_open_sec * 1000)
        else:
            page.wait_for_timeout(settings.close_wait_ms)
        return build_result(ok, failed, notes)
    finally:
        if not keep:
            _close(browser, pw)


def _close(browser: Any, pw: Any) -> None:
    for obj, name in ((browser, "close"), (pw, "stop")):
        if obj is None:
            continue
        try:
            getattr(obj, name)()
        except Exception:
            pass


def _label_needles(label: str, fid: str) -> list[str]:
    needles = [label]
    # first chunk before （ or 必須
    short = re.split(r"[（(【※]", label)[0].strip()
    if short and short not in needles:
        needles.append(short)
    # common form prefixes
    mapping = {
        "email": ["メールアドレス"],
        "planning_aligned": ["プランニング"],
        "urgency": ["至急度"],
        "kamiooya_intro": ["神大家の紹介物件"],
        "drive_folder": ["資料格納場所"],
        "property_name": ["物件名"],
        "self_funds": ["自己資金"],
        "purchase_purpose": ["購入目的"],
        "list_price": ["販売価格"],
        "offer_price": ["買付予定価格"],
        "land_value": ["土地価値"],
        "loan_terms": ["融資を使う場合", "融資依頼先"],
        "nearest_station": ["最寄駅"],
        "building_age": ["築年数"],
        "structure_rooms": ["構造、部屋数", "構造"],
        "annual_rent": ["想定年間家賃"],
        "gross_yield": ["表面利回り"],
        "repair_exterior": ["想定修繕費(外装)", "外装"],
        "repair_interior": ["想定修繕費(内装)", "内装"],
        "repair_total_yield": ["修繕費総額", "修繕後利回り"],
        "monthly_cf": ["修繕後の月CF", "月CF"],
        "occupancy": ["入居状況"],
        "building_residual": ["建物の残価値"],
        "land_sqm": ["土地平米"],
        "building_sqm": ["建物平米"],
        "features_hazard": ["他の特徴", "ハザード"],
        "gas": ["ガス状況", "ガス"],
        "parking": ["駐車場"],
        "transaction_type": ["取引形態"],
        "viewing_done": ["内見"],
        "questions_for_instructor": ["講師に確認したいこと"],
    }
    for n in mapping.get(fid, []):
        if n not in needles:
            needles.append(n)
    return needles


def _try_fill_by_labels(page: Any, needles: list[str], value: str) -> bool:
    if not value:
        return False
    # 1) getByLabel
    for n in needles:
        try:
            loc = page.get_by_label(re.compile(re.escape(n[:20])), exact=False)
            if loc.count() > 0:
                target = loc.first
                tag = (target.evaluate("el => el.tagName") or "").lower()
                if tag in ("input", "textarea", "select"):
                    target.fill(value)
                    return True
        except Exception:
            pass

    # 2) DOM walk: find text containing needle, then nearest input/textarea
    for n in needles:
        try:
            found = page.evaluate(
                """([needle, val]) => {
                  const norm = (s) => (s || '').replace(/\\s+/g, '');
                  // 欄の中の記入例や選択肢は項目名ではないので、探す文字から除く
                  const caption = (el) => {
                    const c = el.cloneNode(true);
                    c.querySelectorAll('textarea, select, script, style').forEach((x) => x.remove());
                    return norm(c.textContent);
                  };
                  const n = norm(needle);
                  const all = Array.from(document.querySelectorAll('label, th, td, div, span, p, dt'));
                  for (const el of all) {
                    const t = caption(el);
                    if (!t || t.length > 200) continue;
                    if (!t.includes(n.slice(0, Math.min(12, n.length)))) continue;
                    let input = el.querySelector('input, textarea, select');
                    if (!input) {
                      const row = el.closest('tr, .field, .form-group, li, dl') || el.parentElement;
                      if (row) input = row.querySelector('input:not([type=hidden]):not([type=submit]):not([type=button]), textarea, select');
                    }
                    if (!input) {
                      let sib = el.nextElementSibling;
                      for (let i = 0; i < 3 && sib && !input; i++, sib = sib.nextElementSibling) {
                        input = sib.querySelector?.('input:not([type=hidden]), textarea, select') ||
                          ((sib.matches?.('input,textarea,select')) ? sib : null);
                      }
                    }
                    if (input && input.type !== 'checkbox' && input.type !== 'radio') {
                      let v = val;
                      if (input.tagName === 'SELECT') {
                        // 同じ文字の選択肢。無ければ、値に含まれる選択肢が1つだけの時それを選ぶ（未内見 → 未）
                        const opts = Array.from(input.options).filter((o) => norm(o.text));
                        const same = opts.filter((o) => norm(o.text) === norm(val));
                        const hit = same.length ? same : opts.filter((o) => norm(val).includes(norm(o.text)));
                        if (hit.length !== 1) return false;
                        v = hit[0].value;
                      }
                      input.focus();
                      input.value = v;
                      input.dispatchEvent(new Event('input', { bubbles: true }));
                      input.dispatchEvent(new Event('change', { bubbles: true }));
                      return true;
                    }
                  }
                  return false;
                }""",
                [n, value],
            )
            if found:
                return True
        except Exception:
            continue
    return False


def persist_result(sb: Any, deal_id: str, result: dict[str, Any]) -> None:
    deal = (
        sb.table("kurashift_re_deals")
        .select("summary_json")
        .eq("id", deal_id)
        .maybe_single()
        .execute()
    )
    # maybe_single は 0 件のとき応答そのものが None（supabase 2.31〜2.34 共通）
    deal = deal.data if deal is not None else None
    if not deal:
        raise ConfigError(f"deal not found: {deal_id}")
    sj = deal.get("summary_json") if isinstance(deal.get("summary_json"), dict) else {}
    sj = dict(sj)
    sj["ops_form_fill"] = {
        "at": now_iso(),
        "status": result.get("status"),
        "filled_count": result.get("filled_count"),
        "failed_count": result.get("failed_count"),
        "failed": result.get("failed"),
        "note": result.get("note"),
    }
    sb.table("kurashift_re_deals").update(
        {"summary_json": sj, "updated_at": now_iso()}
    ).eq("id", deal_id).execute()


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="運営相談フォーム転記（送信なし）")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--deal-id", help="案件の uuid（Supabase の下書きを使う）")
    src.add_argument("--draft-json", type=Path, help="手元の下書き JSON を使う（DB に触れない・試し用）")
    src.add_argument("--check-config", action="store_true", help="設定だけ見る（ネット・ブラウザなし）")
    ap.add_argument("--apply", action="store_true", help="ops_form_fill を summary_json に保存")
    view = ap.add_mutually_exclusive_group()
    view.add_argument("--headed", action="store_true", help="ブラウザ表示（確認用）")
    view.add_argument("--headless", dest="headed", action="store_false", help="画面なし（既定）")
    ap.set_defaults(headed=False)
    ap.add_argument(
        "--keep-open-sec",
        type=int,
        default=-1,
        help="headed 時: >0=秒数維持, -1=閉じない（検証用既定）, 0=すぐ閉じる",
    )
    ap.add_argument(
        "--leave-open",
        action="store_true",
        help="ブラウザを閉じない（--keep-open-sec -1 と同義）",
    )
    ap.add_argument("--dry-run", action="store_true", help="入力せず項目数だけ表示")
    ap.add_argument("--show-values", action="store_true", help="入れる値の先頭も表示する（ログに残る所では使わない）")
    return ap


def read_draft_json(path: Path) -> Any:
    try:
        return json.loads(path.expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ConfigError("--draft-json のファイルを読めません（場所と JSON の形を確かめてください）") from None


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if not (args.deal_id or args.draft_json or args.check_config):
        ap.error("--deal-id が必要です（試しは --draft-json、設定の確認は --check-config）")
    if args.apply and not args.deal_id:
        ap.error("--apply は --deal-id と一緒に使います")
    try:
        return run(args)
    except ConfigError as e:
        raise SystemExit(str(e)) from None


def run(args: argparse.Namespace) -> int:
    settings = load_settings()
    if args.check_config:
        print(json.dumps(config_report(settings), ensure_ascii=False, indent=2))
        return 0

    sb = None
    if args.draft_json:
        draft, source = read_draft_json(args.draft_json), "draft-json"
    else:
        sb = sb_client()
        from jarvis_kurashift_re_inquiry import get_deal  # noqa: E402

        draft = _sj(get_deal(sb, args.deal_id)).get("ops_form_draft")
        source = f"deal={args.deal_id[:8]}…"
    filled = load_filled(draft)
    form_url = resolve_form_url(draft, settings)
    print(f"# {source} fields={len(filled)} url={form_url}")
    for f in filled[:5]:
        print(f"  · {f['label'][:40]}: " + (f["value"][:60] if args.show_values else f"{len(f['value'])}文字"))
    if len(filled) > 5:
        print(f"  … +{len(filled) - 5}")

    if args.dry_run:
        print("# dry-run: skip browser")
        return 0

    result = fill_form(
        form_url=form_url,
        filled=filled,
        headed=args.headed,
        keep_open_sec=-1 if args.leave_open else args.keep_open_sec,
        settings=settings,
    )
    print(
        f"# result status={result['status']} filled={result['filled_count']} "
        f"failed={result['failed_count']} note={result.get('note')}"
    )
    if args.apply:
        persist_result(sb, args.deal_id, result)
        print(f"# ops_form_fill saved to deal {args.deal_id[:8]}…")

    print("KURASHIFT_RESULT:" + json.dumps(result, ensure_ascii=False))
    sys.stdout.flush()

    if _KEEP_BROWSER is not None:
        print("# leave-open: keeping browser (Ctrl+C or close window to end)")
        sys.stdout.flush()
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            print("# leave-open interrupted")
        finally:
            _close(_KEEP_BROWSER, _KEEP_PW)

    return 0 if result.get("filled_count", 0) > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
