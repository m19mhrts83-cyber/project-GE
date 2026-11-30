#!/usr/bin/env python3
"""
新しく登録した明細を『集計に含めない』にし、再読み込みで確認して、戻せる記録を残す。

証券の増収・減収（評価の値動きメモ）は履歴として残すが、収支の集計には入れない。
Zaim の新規入力画面には集計の設定欄が無い（2026-11 の画面で確認）ため、登録のあとに
編集画面の『集計の設定』を変える（zaim_money_edit の操作）。画面操作は呼ぶ側が zedit として
渡すので、このファイルは Playwright 非依存で CI でテストできる。

記録: .jarvis_state/zaim_money_create_log.json（非公開・gitignore 済み）。

  python zaim_exclude_after_create.py --list                       # 記録を見る（Zaim は開かない）
  python zaim_exclude_after_create.py --retry                      # 未確認の分（dry-run）
  python zaim_exclude_after_create.py --retry --apply --yes        # 未確認の分を除外し直す（再登録はしない）
  python zaim_exclude_after_create.py --revert 12345678            # 明細IDで『含める』に戻す（dry-run）
  python zaim_exclude_after_create.py --revert 12345678 --apply --yes
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import zaim_row_match as zmatch

JST = timezone(timedelta(hours=9))
REPO = Path(__file__).resolve().parents[4]
RECORD_PATH = REPO / ".jarvis_state" / "zaim_money_create_log.json"

# zaim_money_create の終了コード
EXIT_OK = 0
EXIT_FAIL = 1  # 登録できていない
EXIT_EXCLUDE_UNCONFIRMED = 4  # 登録はできたが『集計に含めない』を確認できない（再登録してはいけない）

# 区分・内訳にこの語がある明細は、指定が無くても必ず『集計に含めない』
VALUATION_WORDS = ("増収", "減収")

ST_REGISTERED = "registered"  # 登録直後（除外はまだ確認していない）
ST_EXCLUDED = "excluded"
ST_UNCONFIRMED = "exclude_unconfirmed"
ST_REVERTED = "reverted"
PENDING = (ST_REGISTERED, ST_UNCONFIRMED)

DEFAULT_ATTEMPTS = 2


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def requires_exclude(category: str, genre: str = "") -> bool:
    text = f"{category or ''} {genre or ''}"
    return any(w in text for w in VALUATION_WORDS)


# ---------------------------------------------------------------- 記録
def load_record(path: Path | None = None) -> dict[str, Any]:
    """無ければ空。壊れていて読めないときは例外（『記録なし』とみなすと二重登録になる）。"""
    path = path or RECORD_PATH
    if not path.is_file():
        return {"entries": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise RuntimeError(f"記録の形が想定と違う: {path}")
    return data


def save_record(data: dict[str, Any], path: Path | None = None) -> None:
    path = path or RECORD_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def entry_key(*, date: str, kind: str, amount: int, account: str, comment: str) -> str:
    return "|".join([date, kind, str(int(amount)), account or "", (comment or "")[:80]])


def key_of(entry: dict[str, Any]) -> str:
    return entry_key(
        date=str(entry.get("date") or ""),
        kind=str(entry.get("kind") or ""),
        amount=int(entry.get("amount") or 0),
        account=str(entry.get("account") or ""),
        comment=str(entry.get("comment") or ""),
    )


def find_entry(rec: dict[str, Any], key: str) -> dict[str, Any] | None:
    for e in reversed(rec.get("entries") or []):
        if e.get("key") == key:
            return e
    return None


def upsert_entry(entry: dict[str, Any], path: Path | None = None) -> None:
    rec = load_record(path)
    old = find_entry(rec, entry["key"])
    if old is None:
        rec["entries"].append(dict(entry))
    else:
        old.update(entry)
    save_record(rec, path)


def exclude_pending(weekly_state: dict[str, Any], path: Path | None = None) -> bool:
    """週次スクリプト用: 前回の登録が『除外未確認』のままか。記録で除外済み・戻し済みなら False。"""
    if weekly_state.get("last_exclude_ok") is not False:
        return False
    try:
        hit = find_entry(load_record(path), key_of(weekly_state.get("last_entry") or {}))
    except Exception:
        return True
    return not (hit and hit.get("status") in (ST_EXCLUDED, ST_REVERTED))


# ---------------------------------------------------------------- 画面
def read_day(zedit: Any, page: Any, day: str, amount: int) -> list[dict[str, Any]] | None:
    """日別一覧の行。行が無いと確かめられたら []、読めなければ None。"""
    try:
        return zedit.rows_for_day(page, day, amount)
    except zedit.EditError as e:
        if str(e) == zmatch.R_NO_ROWS and zedit.search_form_present(page):
            return []
        return None
    except Exception:
        return None


def snapshot_ids(zedit: Any, page: Any, day: str, amount: int) -> set[str] | None:
    """登録前の明細ID。読めなければ None（このときはメモが一致する行だけを対象にする）。"""
    rows = read_day(zedit, page, day, amount)
    if rows is None:
        return None
    return {i for i in (zmatch.edit_id_from_url(r.get("edit_url")) for r in rows) if i}


def find_new_row(
    zedit: Any,
    page: Any,
    *,
    day: str,
    amount: int,
    account: str = "",
    memo: str = "",
    before_ids: set[str] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    rows = read_day(zedit, page, day, amount)
    if rows is None:
        return None, "日別一覧を読めない"
    return zmatch.pick_new_row(
        rows, amount=amount, before_ids=before_ids, account=account, memo=memo
    )


def ensure_excluded(
    zedit: Any,
    page: Any,
    *,
    day: str,
    amount: int,
    account: str = "",
    memo: str = "",
    before_ids: set[str] | None = None,
    zaim_id: str = "",
    attempts: int = DEFAULT_ATTEMPTS,
) -> dict[str, Any]:
    """
    登録した明細を『ちょうど1件』に特定して除外し、再読み込みで確認する。
    戻り値: {ok, zaim_id, prev_agg, message}。ok は再読み込みで除外を確認できたときだけ True。
    """
    out: dict[str, Any] = {"ok": False, "zaim_id": zaim_id or "", "prev_agg": None, "message": ""}
    for _ in range(max(1, attempts)):
        if out["zaim_id"]:
            rows = read_day(zedit, page, day, amount)
            if rows is None:
                out["message"] = "日別一覧を読めない"
                continue
            row, why = zmatch.find_by_id(rows, out["zaim_id"]), zmatch.R_ID_NOT_FOUND
        else:
            row, why = find_new_row(
                zedit, page, day=day, amount=amount, account=account, memo=memo, before_ids=before_ids
            )
        if row is None:
            out["message"] = why
            continue
        out["zaim_id"] = zmatch.edit_id_from_url(row.get("edit_url")) or ""
        if row.get("calc") == zmatch.CALC_EXCLUDE:
            out.update(ok=True, message="ok")
            return out
        prev = zmatch.agg_value_from_title(row.get("calc_title")) or "10"
        try:
            r = zedit.change_aggregate_by_id(
                page,
                day=day,
                amount=amount,
                zaim_id=out["zaim_id"],
                value="exclude",
                expect_prev_value=prev,
                shot_prefix="create_exclude",
            )
        except Exception as e:
            out["message"] = f"集計の変更中にエラー: {type(e).__name__}"
            continue
        if r.get("prev_agg") not in (None, "0"):
            out["prev_agg"] = r.get("prev_agg")
        if r.get("ok") and r.get("verified"):
            out.update(ok=True, message="ok")
            return out
        out["message"] = str(r.get("message") or "反映を確認できない")
    return out


def after_submit(
    zedit: Any,
    page: Any,
    entry: dict[str, Any],
    *,
    before_ids: set[str] | None = None,
    path: Path | None = None,
) -> dict[str, Any]:
    """
    登録ボタンのあと（＝Zaim に明細がある）に呼ぶ。例外は外へ出さない
    （外に出すと呼び出し側が『未登録』とみなして二重登録する）。
    entry: {date, kind, amount, account, category, genre, comment, zaim_id?}
    """
    e = {**entry, "key": key_of(entry)}
    e.setdefault("registered_at", now_iso())
    e["status"] = ST_REGISTERED
    _try_upsert(e, path)
    try:
        res = ensure_excluded(
            zedit,
            page,
            day=str(e["date"]),
            amount=int(e["amount"]),
            account=str(e.get("account") or ""),
            memo=str(e.get("comment") or ""),
            before_ids=before_ids,
            zaim_id=str(e.get("zaim_id") or ""),
        )
    except Exception as exc:
        res = {"ok": False, "zaim_id": e.get("zaim_id") or "", "prev_agg": None,
               "message": f"除外の確認中にエラー: {type(exc).__name__}"}
    e.update(
        status=ST_EXCLUDED if res["ok"] else ST_UNCONFIRMED,
        zaim_id=res.get("zaim_id") or "",
        message=res.get("message") or "",
        checked_at=now_iso(),
    )
    if res.get("prev_agg"):
        e["prev_agg"] = res["prev_agg"]
    _try_upsert(e, path)
    return res


def _try_upsert(entry: dict[str, Any], path: Path | None) -> None:
    try:
        upsert_entry(entry, path)
    except Exception as exc:
        print(f"# 記録を保存できない: {type(exc).__name__}: {exc}", file=sys.stderr)


# ---------------------------------------------------------------- 知らせる
def _kind_ja(kind: str) -> str:
    return {"payment": "支出", "income": "収入"}.get(kind, kind)


def pending_line(entry: dict[str, Any], reason: str) -> str:
    """標準エラーの最後に出す1行（週次の失敗理由になる）。"""
    return (
        "【要手動】Zaim に登録済みだが『集計に含めない』を確認できない（再登録しない）: "
        f"{entry.get('date')} {_kind_ja(str(entry.get('kind') or ''))} "
        f"¥{int(entry.get('amount') or 0):,} / {reason}"
    )


def slack_text(entry: dict[str, Any], reason: str, zaim_id: str = "") -> str:
    return "\n".join(
        [
            "【要手動】613 集計除外｜Zaimに登録済み・除外は未確認",
            "",
            f"・{entry.get('date')} {_kind_ja(str(entry.get('kind') or ''))} "
            f"¥{int(entry.get('amount') or 0):,}（明細ID {zaim_id or '不明'}）",
            f"・理由: {reason}",
            "",
            "・再登録しない。Zaim で『集計に含めない』にする",
        ]
    )


# ---------------------------------------------------------------- CLI（やり直し・戻す）
def pick_retry(rec: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in rec.get("entries") or [] if e.get("status") in PENDING]


def pick_revert(rec: dict[str, Any], ids: list[str]) -> list[dict[str, Any]]:
    """この仕組みが『含める(10)』から除外にした記録だけを戻せる。"""
    want = {str(i) for i in ids}
    return [
        e
        for e in rec.get("entries") or []
        if str(e.get("zaim_id") or "") in want
        and e.get("status") == ST_EXCLUDED
        and e.get("prev_agg") == "10"
    ]


def revert_one(zedit: Any, page: Any, entry: dict[str, Any], *, path: Path | None = None) -> tuple[bool, str]:
    day, amount, zid = str(entry["date"]), int(entry["amount"]), str(entry["zaim_id"])
    rows = read_day(zedit, page, day, amount)
    if rows is None or zmatch.find_by_id(rows, zid) is None:
        return False, zmatch.R_ID_NOT_FOUND
    r = zedit.change_aggregate_by_id(
        page, day=day, amount=amount, zaim_id=zid, value="include",
        expect_prev_value="0", shot_prefix="create_revert",
    )
    if not (r.get("ok") and r.get("verified")):
        return False, str(r.get("message") or "反映を確認できない")
    upsert_entry({**entry, "status": ST_REVERTED, "reverted_at": now_iso()}, path)
    return True, "ok"


def _line(e: dict[str, Any]) -> str:
    return (
        f"  {e.get('date')} {_kind_ja(str(e.get('kind') or ''))} ¥{int(e.get('amount') or 0):,} "
        f"状態={e.get('status')} zaim_id={e.get('zaim_id') or '-'}"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--retry", action="store_true")
    mode.add_argument("--revert", nargs="+", metavar="ZAIM_ID")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args(argv)

    rec = load_record()
    if args.list:
        for e in rec["entries"][-30:]:
            print(_line(e))
        print(f"# {len(rec['entries'])}件（未確認 {len(pick_retry(rec))}件）")
        return 0

    targets = pick_retry(rec) if args.retry else pick_revert(rec, args.revert)
    print(f"# {'除外し直す' if args.retry else '含めるに戻す'}対象 {len(targets)}件")
    for e in targets:
        print(_line(e))
    if not args.apply:
        print("# dry-run: Zaim は変更しません（--apply --yes で実行）")
        return 0
    if not args.yes:
        print("確認: --apply には --yes も必要です", file=sys.stderr)
        return 1
    if not targets:
        return 0

    import zaim_money_edit as zedit  # Playwright が必要なので遅延 import

    fail = 0
    with zedit.web_session(headless=not args.headed) as page:
        for e in targets:
            if args.retry:
                r = after_submit(zedit, page, e)
                ok, msg = bool(r["ok"]), str(r["message"])
            else:
                ok, msg = revert_one(zedit, page, e)
            print(f"  {'OK' if ok else 'NG'}: {msg}")
            fail += 0 if ok else 1
    return 0 if fail == 0 else EXIT_EXCLUDE_UNCONFIRMED


if __name__ == "__main__":
    raise SystemExit(main())
