#!/usr/bin/env python3
"""業者開拓（S2）・管理会社開拓（S9）の「印の記録」→ 業者表へ反映（AI を呼ばない）。

段階1（2026-12-02）:
  - 番頭さん等が Supabase の kurashift_vendor_marks に 1 行ずつ INSERT（`--mark` 相当）。
  - 本スクリプトが未反映の印を読み、業者表（kurashift_re_vendors / kurashift_re_mgmt_vendors）
    の状態・メモ・日付を更新し applied_at を入れる。
  - 移行期間（段階2で読み先を Supabase に切り替えるまで）は YAML 台帳にも同じ印を当てる。
    既存の YAML→Supabase sync（jarvis_kurashift_vendor_sync.py 等）が全行 upsert するため、
    YAML に当てないと次の sync で印が上書きされて消える。YAML が無い環境（GHA 等）では
    印を「未反映」のまま残し、Supabase だけ先に変えることはしない（--db-only で明示した時だけ例外）。
  - 規則は既存の --apply-marks / --mark と同じ（状態の種類・送信日・冪等な note 追記・
    mgmt の precheck_sent_at と vacancy_listing_ok・discovered_url の補完）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_marks_apply.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_marks_apply.py --apply
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_marks_apply.py --apply --retry-errors
  # 書き手と同じ経路（publishable key ＋ x-marks-token）で 1 件記録（Orca・手動・疎通確認用）
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_marks_apply.py \\
    --post-mark chubu-001 --list re --status contacted --note "Web送信 2026-12-02" --source manual
  # トークン登録用の sha256（平文は出さない。値は .env.jarvis_private の KURASHIFT_VENDOR_MARKS_TOKEN）
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_marks_apply.py --print-token-hash
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_kurashift_mgmt_vendor_list as mgmt_list  # noqa: E402
import jarvis_kurashift_vendor_list as re_list  # noqa: E402

MARKS_TABLE = "kurashift_vendor_marks"
VENDOR_TABLES = {"re": "kurashift_re_vendors", "mgmt": "kurashift_re_mgmt_vendors"}
# 台帳スクリプトと同じく、YAML が変わったら GHA 見守り用 Secret に追従させる
LIST_SECRETS = {"re": "KURASHIFT_RE_VENDOR_LIST_B64", "mgmt": "KURASHIFT_MGMT_VENDOR_LIST_B64"}
LIST_MODULES = {"re": re_list, "mgmt": mgmt_list}
# --mark と同じ種類（両台帳の STATUSES は同一）
STATUSES = re_list.STATUSES
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# 業者表で印が触る列（YAML から投影し直して Supabase へ送る）
# channel: フォームの止まり（ロボット確認・Googleサインイン）でメールへ回す印（2026-12-18・12/23 電話の道をやめた）
MARK_COLUMNS = {
    "re": (
        "status",
        "contacted_at",
        "replied_at",
        "notes",
        "last_result",
        "url",
        "contact_url",
        "channel",
        "updated_at",
    ),
    "mgmt": (
        "status",
        "channel",
        "contacted_at",
        "replied_at",
        "notes",
        "last_result",
        "url",
        "contact_url",
        "precheck_sent_at",
        "vacancy_listing_ok",
        "services",
        "property_lane",
        "updated_at",
    ),
}

TRUE_WORDS = ("true", "1", "ok", "yes", "可")
FALSE_WORDS = ("false", "0", "ng", "no", "不可")
NULL_WORDS = ("null", "none", "-")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def jst_date(ts: str | None) -> str:
    if ts:
        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(ZoneInfo("Asia/Tokyo")).date().isoformat()
        except ValueError:
            pass
    return re_list.today_jst()


def _valid_date(s: Any) -> str:
    s = str(s or "").strip()[:10]
    if not DATE_RE.match(s):
        return ""
    try:
        datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return ""
    return s


def parse_tristate(raw: Any) -> tuple[bool, bool | None]:
    """(指定あり, 値)。mgmt --vacancy-listing-ok と同じ語を受ける。"""
    if raw is None or raw == "":
        return False, None
    if isinstance(raw, bool):
        return True, raw
    s = str(raw).strip().lower()
    if s in TRUE_WORDS:
        return True, True
    if s in FALSE_WORDS:
        return True, False
    if s in NULL_WORDS:
        return True, None
    raise ValueError(f"invalid vacancy_listing_ok: {raw}")


def validate_mark(mark: dict[str, Any]) -> str:
    """不正なら理由（apply_error 用）。正しければ空。"""
    lst = str(mark.get("list") or "")
    if lst not in VENDOR_TABLES:
        return f"invalid list: {lst}"
    vid = str(mark.get("vendor_id") or "").strip()
    if not vid:
        return "vendor_id required"
    if lst == "re" and vid.startswith(("mgmt-", "repair-")):
        return f"vendor_id prefix does not match list=re: {vid}"
    if lst == "mgmt" and not vid.startswith("mgmt-"):
        return f"vendor_id prefix does not match list=mgmt: {vid}"
    status = str(mark.get("status") or "").strip().lower()
    if status not in STATUSES:
        return f"invalid status: {status}"
    extra = mark.get("extra") or {}
    if not isinstance(extra, dict):
        return "extra must be an object"
    if "vacancy_listing_ok" in extra:
        if lst != "mgmt":
            return "vacancy_listing_ok is mgmt only"
        try:
            parse_tristate(extra.get("vacancy_listing_ok"))
        except ValueError as e:
            return str(e)
    for k in ("at", "precheck_sent_at"):
        if extra.get(k) not in (None, "") and not _valid_date(extra.get(k)):
            return f"invalid {k} (YYYY-MM-DD): {extra.get(k)}"
    if extra.get("precheck_sent_at") and lst != "mgmt":
        return "precheck_sent_at is mgmt only"
    for k in ("kodate_mgmt_ok", "property_lane"):
        if extra.get(k) not in (None, "") and lst != "mgmt":
            return f"{k} is mgmt only"
    if extra.get("kodate_mgmt_ok") not in (None, ""):
        try:
            parse_tristate(extra.get("kodate_mgmt_ok"))
        except ValueError:
            return f"invalid kodate_mgmt_ok: {extra.get('kodate_mgmt_ok')}"
    lane = extra.get("property_lane")
    if lane not in (None, "") and lane not in mgmt_list.LANES:
        return f"invalid property_lane: {lane}"
    if extra.get("result") not in (None, "") and len(str(extra.get("result"))) > 500:
        return "result too long (<=500)"
    url = str(extra.get("discovered_url") or "").strip()
    if url and not re.match(r"^https?://\S+$", url):
        return f"invalid discovered_url: {url[:80]}"
    return ""


def send_date_for(mark: dict[str, Any]) -> str:
    """送信日: extra.at → note 内の YYYY-MM-DD → 印の記録日（JST）。"""
    extra = mark.get("extra") or {}
    return (
        _valid_date(extra.get("at"))
        or re_list._date_from_note(str(mark.get("note") or ""))
        or jst_date(mark.get("marked_at"))
    )


def apply_mark_to_vendor(v: dict[str, Any], mark: dict[str, Any]) -> bool:
    """1 社の dict（YAML 行 or DB 行）へ印を当てる。変更があれば True。冪等。"""
    lst = mark["list"]
    status = str(mark["status"]).strip().lower()
    note = str(mark.get("note") or "").strip()
    extra = mark.get("extra") or {}
    send_date = send_date_for(mark)
    changed = re_list._apply_one_mark(v, status=status, note=note, send_date=send_date, kind=lst)

    if lst == "mgmt":
        given, val = parse_tristate(extra.get("vacancy_listing_ok"))
        if given:
            if v.get("vacancy_listing_ok") is not val or "vacancy_listing_ok" not in v:
                v["vacancy_listing_ok"] = val
                changed = True
            # mgmt --mark と同じ: 返信で「空室掲載不可」なら skip
            if val is False and status == "replied" and v.get("status") != "skip":
                v["status"] = "skip"
                changed = True
        kg, kval = parse_tristate(extra.get("kodate_mgmt_ok"))
        if kg and kval is not None:
            services = dict(v.get("services")) if isinstance(v.get("services"), dict) else {}
            if services.get("kodate_mgmt_ok") is not kval:
                services["kodate_mgmt_ok"] = kval
                v["services"] = services
                changed = True
        lane = str(extra.get("property_lane") or "").strip()
        if lane and v.get("property_lane") != lane:
            v["property_lane"] = lane
            changed = True
        pre = _valid_date(extra.get("precheck_sent_at"))
        if pre and str(v.get("precheck_sent_at") or "")[:10] != pre:
            v["precheck_sent_at"] = pre
            changed = True

    result = str(extra.get("result") or "").strip()
    if result and str(v.get("last_result") or "") != result:
        v["last_result"] = result
        changed = True
    discovered = str(extra.get("discovered_url") or "").strip() or re_list.extract_discovered_url(note)
    if discovered:
        if not str(v.get("contact_url") or "").strip():
            v["contact_url"] = discovered
            changed = True
        if not str(v.get("url") or "").strip():
            v["url"] = discovered
            changed = True
    if changed:
        v["updated_at"] = now_iso()
    return changed


def db_fields_from_vendor(lst: str, v: dict[str, Any]) -> dict[str, Any]:
    """YAML 行を既存 sync と同じ形に投影し、印が触る列だけ取り出す。"""
    synced_at = now_iso()
    if lst == "re":
        from jarvis_kurashift_vendor_sync import vendor_row
    else:
        from jarvis_kurashift_mgmt_vendor_sync import vendor_row
    row = vendor_row(dict(v), synced_at=synced_at)
    out = {k: row.get(k) for k in MARK_COLUMNS[lst]}
    out["updated_at"] = synced_at
    return out


def db_fields_from_row(lst: str, row: dict[str, Any]) -> dict[str, Any]:
    out = {k: row.get(k) for k in MARK_COLUMNS[lst]}
    for k in ("contacted_at", "replied_at", "precheck_sent_at"):
        if k in out:
            out[k] = (str(out[k])[:10] if out[k] else None)
    for k, val in list(out.items()):
        if val == "" and k not in ("notes",):
            out[k] = None
    if out.get("notes") == "":
        out["notes"] = None
    return out


class Store(Protocol):
    def fetch_pending(self, *, limit: int, retry_errors: bool) -> list[dict[str, Any]]: ...
    def get_vendor(self, lst: str, vid: str) -> dict[str, Any] | None: ...
    def update_vendor(self, lst: str, vid: str, fields: dict[str, Any]) -> None: ...
    def finish(self, mark_id: str, *, result: str | None, error: str | None) -> None: ...


class SupabaseStore:
    def __init__(self) -> None:
        url = os.environ.get("JARVIS_SUPABASE_URL")
        key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
        if not url or not key:
            raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
        from supabase import create_client

        self.sb = create_client(url, key)

    def fetch_pending(self, *, limit: int, retry_errors: bool) -> list[dict[str, Any]]:
        q = self.sb.table(MARKS_TABLE).select("*").is_("applied_at", "null")
        if not retry_errors:
            q = q.is_("apply_error", "null")
        return list(q.order("marked_at").order("created_at").limit(limit).execute().data or [])

    def get_vendor(self, lst: str, vid: str) -> dict[str, Any] | None:
        rows = self.sb.table(VENDOR_TABLES[lst]).select("*").eq("id", vid).limit(1).execute().data
        return rows[0] if rows else None

    def update_vendor(self, lst: str, vid: str, fields: dict[str, Any]) -> None:
        self.sb.table(VENDOR_TABLES[lst]).update(fields).eq("id", vid).execute()

    def insert_marks(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        res = self.sb.table(MARKS_TABLE).insert(rows).execute()
        return list(res.data or [])

    def finish(self, mark_id: str, *, result: str | None, error: str | None) -> None:
        body: dict[str, Any] = {"apply_error": (error or None) and error[:500]}
        if error:
            body["applied_at"] = None
            body["apply_result"] = None
        else:
            body["applied_at"] = now_iso()
            body["apply_result"] = result
        self.sb.table(MARKS_TABLE).update(body).eq("id", mark_id).execute()


def _ledger_ready(lst: str) -> bool:
    """台帳が読めるか（段階2: DB 正本なら常に True、YAML ならファイルの有無）。"""
    return bool(LIST_MODULES[lst].ledger_available())


def apply_pending(
    store: Store,
    *,
    dry_run: bool,
    limit: int = 200,
    retry_errors: bool = False,
    db_only: bool = False,
) -> dict[str, Any]:
    marks = store.fetch_pending(limit=limit, retry_errors=retry_errors)
    return apply_rows(store, marks, dry_run=dry_run, db_only=db_only)


def apply_rows(
    store: Store,
    marks: list[dict[str, Any]],
    *,
    dry_run: bool,
    db_only: bool = False,
) -> dict[str, Any]:
    ledgers: dict[str, dict[str, Any]] = {}

    def ledger(lst: str) -> dict[str, Any]:
        if lst not in ledgers:
            mod = LIST_MODULES[lst]
            data = mod.load_list()
            ledgers[lst] = {"mod": mod, "data": data, "index": mod.vendor_index(data)}
        return ledgers[lst]

    applied: list[dict[str, Any]] = []
    unchanged: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []

    for mark in marks:
        mid = str(mark.get("id"))
        mark = {**mark, "status": str(mark.get("status") or "").strip().lower()}
        mark["vendor_id"] = str(mark.get("vendor_id") or "").strip()
        item = {"mark_id": mid, "list": mark.get("list"), "vendor_id": mark["vendor_id"], "status": mark["status"]}
        err = validate_mark(mark)
        if err:
            errors.append({**item, "error": err})
            if not dry_run:
                store.finish(mid, result=None, error=err)
            continue
        lst = mark["list"]
        vid = mark["vendor_id"]
        use_yaml = _ledger_ready(lst) and not db_only
        if not use_yaml and not db_only:
            # YAML が無いと次の sync で消えるため、ここでは当てずに残す（エラーにもしない）
            deferred.append({**item, "reason": "yaml ledger missing"})
            continue
        try:
            if use_yaml:
                led = ledger(lst)
                v = led["index"].get(vid)
                if v is None:
                    raise LookupError(f"vendor not found ({lst}): {vid}")
                changed = apply_mark_to_vendor(v, mark)
                fields = {} if led["mod"].ledger_db_mode() else db_fields_from_vendor(lst, v)
                if not dry_run:
                    if changed:
                        led["mod"].save_list(led["data"])
                    if not led["mod"].ledger_db_mode():
                        # 段階1（YAML 正本）: 表にも同じ値を当てる。段階2は save_list が表へ書く
                        store.update_vendor(lst, vid, fields)
            else:
                row = store.get_vendor(lst, vid)
                if row is None:
                    raise LookupError(f"vendor not found ({lst}): {vid}")
                row = dict(row)
                changed = apply_mark_to_vendor(row, mark)
                if changed and not dry_run:
                    store.update_vendor(lst, vid, db_fields_from_row(lst, row))
        except LookupError as e:
            errors.append({**item, "error": str(e)})
            if not dry_run:
                store.finish(mid, result=None, error=str(e))
            continue
        except Exception as e:  # noqa: BLE001
            msg = f"apply failed: {type(e).__name__}: {str(e)[:200]}"
            errors.append({**item, "error": msg})
            if not dry_run:
                store.finish(mid, result=None, error=msg)
            continue
        result = "applied" if changed else "unchanged"
        (applied if changed else unchanged).append(item)
        if not dry_run:
            store.finish(mid, result=result, error=None)

    return {
        "ok": not errors,
        "fetched": len(marks),
        "applied": len(applied),
        "unchanged": len(unchanged),
        "failed": len(errors),
        "deferred": len(deferred),
        "applied_items": applied,
        "errors": errors,
        "deferred_items": deferred,
        "dry_run": dry_run,
        "mode": "db_only" if db_only else ("ledger_db" if all(LIST_MODULES[k].ledger_db_mode() for k in LIST_MODULES) else "yaml+db"),
    }


def record_and_apply(
    marks: list[dict[str, Any]],
    *,
    source: str = "orca",
    dry_run: bool,
    store: Any = None,
) -> dict[str, Any]:
    """--mark / --apply-marks（段階2）: 記録表へ INSERT してから、その印だけすぐ反映する。

    marks: [{list, vendor_id, status, note, extra}]。dry_run では記録せず当てた結果だけ見る。
    """
    rows = [
        {
            "list": m["list"],
            "vendor_id": str(m["vendor_id"]),
            "status": str(m.get("status") or "").strip().lower(),
            "note": str(m.get("note") or "")[:2000],
            "extra": {k: v for k, v in (m.get("extra") or {}).items() if v not in (None, "")},
            "source": source,
        }
        for m in marks
    ]
    if not rows:
        return apply_rows(store, [], dry_run=dry_run)
    if dry_run:
        stamp = now_iso()
        fake = [{**r, "id": f"dry-{i}", "marked_at": stamp} for i, r in enumerate(rows)]
        return apply_rows(store, fake, dry_run=True)
    store = store or SupabaseStore()
    inserted = store.insert_marks(rows)
    return apply_rows(store, inserted, dry_run=False)


TOKEN_ENV = "KURASHIFT_VENDOR_MARKS_TOKEN"


def post_mark(
    *, vendor_id: str, lst: str, status: str, note: str, source: str, extra: dict[str, Any]
) -> dict[str, Any]:
    """番頭さん等と同じ経路で 1 件 INSERT（anon + x-marks-token。service role は使わない）。"""
    import urllib.error
    import urllib.request

    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("JARVIS_SUPABASE_PUBLISHABLE_KEY") or os.environ.get("JARVIS_SUPABASE_ANON_KEY")
    token = os.environ.get(TOKEN_ENV)
    if not url or not key or not token:
        return {"ok": False, "error": f"JARVIS_SUPABASE_URL / JARVIS_SUPABASE_PUBLISHABLE_KEY / {TOKEN_ENV} が必要です"}
    body = {"list": lst, "vendor_id": vendor_id, "status": status, "note": note, "source": source, "extra": extra}
    req = urllib.request.Request(
        f"{url}/rest/v1/{MARKS_TABLE}",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "apikey": key,
            "Content-Type": "application/json",
            "Prefer": "return=minimal",
            "x-marks-token": token,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return {"ok": True, "http_status": r.status}
    except urllib.error.HTTPError as e:
        return {"ok": False, "http_status": e.code, "error": e.read().decode("utf-8", "replace")[:300]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="業者表・YAML に反映して applied_at を入れる")
    ap.add_argument("--dry-run", action="store_true", help="読むだけ（何も書かない）")
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--retry-errors", action="store_true", help="apply_error の付いた印も再試行")
    ap.add_argument(
        "--db-only",
        action="store_true",
        help="YAML を使わず Supabase 行だけ更新（段階2以降用。段階1では次の sync で上書きされる）",
    )
    ap.add_argument("--post-mark", metavar="VENDOR_ID", help="印を 1 件記録（書き手と同じ経路）")
    ap.add_argument("--list", dest="lst", choices=sorted(VENDOR_TABLES), default="re")
    ap.add_argument("--status", default="contacted")
    ap.add_argument("--note", default="")
    ap.add_argument("--source", default="manual", choices=["banto", "hawk", "orca", "manual"])
    ap.add_argument("--extra", default="{}", help='JSON 例: {"vacancy_listing_ok": true}')
    ap.add_argument("--print-token-hash", action="store_true")
    args = ap.parse_args()
    if args.print_token_hash:
        tok = os.environ.get(TOKEN_ENV) or ""
        if not tok:
            print(f"{TOKEN_ENV} が未設定です", file=sys.stderr)
            return 1
        print(hashlib.sha256(tok.encode("utf-8")).hexdigest())
        return 0
    if args.post_mark:
        out = post_mark(
            vendor_id=args.post_mark,
            lst=args.lst,
            status=args.status,
            note=args.note,
            source=args.source,
            extra=json.loads(args.extra or "{}"),
        )
        print(json.dumps(out, ensure_ascii=False))
        return 0 if out.get("ok") else 1
    if os.environ.get("JARVIS_VENDOR_MARKS_APPLY_DISABLE") == "1":
        print("📎 vendor_marks_apply: disabled（env）")
        return 0
    dry = not args.apply or args.dry_run
    import jarvis_vendor_list_secret_sync as secret_sync

    before = {k: secret_sync._digest(Path(LIST_MODULES[k].LIST_PATH)) for k in LIST_MODULES}
    try:
        out = apply_pending(
            SupabaseStore(),
            dry_run=dry,
            limit=max(1, args.limit),
            retry_errors=args.retry_errors,
            db_only=args.db_only,
        )
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if MARKS_TABLE in msg and ("does not exist" in msg or "PGRST205" in msg or "schema cache" in msg):
            # マイグレーション未適用の間は 15 分ポーリングを汚さない
            print(f"📎 vendor_marks_apply: {MARKS_TABLE} 未作成のためスキップ")
            return 0
        raise
    if not dry and not secret_sync._disabled():
        for k, mod in LIST_MODULES.items():
            after = secret_sync._digest(Path(mod.LIST_PATH))
            if after is not None and after != before[k]:
                ok, msg = secret_sync.sync_secret(Path(mod.LIST_PATH), LIST_SECRETS[k])
                print(f"{'📎' if ok else '⚠️'} secret sync ({k}): {msg}", file=sys.stderr)
    print(
        f"📎 vendor_marks_apply: 取得 {out['fetched']} · 反映 {out['applied']} · 変化なし {out['unchanged']}"
        f" · 失敗 {out['failed']} · 保留 {out['deferred']}{' (dry-run)' if dry else ''}"
    )
    print("VENDOR_MARKS_RESULT:" + json.dumps(out, ensure_ascii=False))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
