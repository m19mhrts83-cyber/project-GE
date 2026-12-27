#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""神大家AIナビ: 申込シートを読み、自動承認・停止の判定用に Supabase へ反映する（案A、2026-12-09 第5回運営協議）。

読む物: オレンジフォーム連携の申込シート「【神大家AIナビ】ユーザー管理表」
  （12/9 に運営から matsuno.estate@gmail.com へ共有。estate アカウントの OAuth で読む）
書く物: Supabase（東京）の qa_application_entries / qa_application_meta
  - 会員番号＋メールのハッシュ（lib/applicationAccess.ts の applicationKey と同じ）
  - ステータスの振り分け（paid / unpaid / withdrawn / unknown。文言の表は config/kamiooya_application_status.json）
  - シートのステータスの文言（管理画面でシートと同じ言葉で出すため）、登録日（月初の件数用）
  氏名・会員番号・メール・電話の平文は Supabase にも画面にもログにも出さない。出すのは件数だけ。

停止の決まり（12/10 決定版）: 空欄＝まだ承認しない（停止もしない）。退会・滞納は、変わった日（＝この同期で初めて見た日、JST）の
翌月1日から停止。支払い済みに戻れば停止の日を消す（再び使える）。判定は raimo-auth（lib/applicationAccess.ts）。

安全:
  - 見出し（会員番号・メールアドレス・ステータス）が見つからない＝シートの形が変わった → 何も書かずに失敗
  - 前回より行が2割以上減った（前回10件以上） → 何も書かずに失敗（--allow-drop で上書き）
  - 1つの SQL で反映（途中で失敗すれば何も変わらない）

例（Mac）:
  ~/selenium_env/venv/bin/python scripts/kamiooya_application_sync.py --dry-run   # 件数だけ表示
  ~/selenium_env/venv/bin/python scripts/kamiooya_application_sync.py             # 反映
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STATUS_CONFIG = REPO / "config" / "kamiooya_application_status.json"
STATES = ("paid", "unpaid", "withdrawn")
LABEL_MAX = 40


def normalize_member_no(v: object) -> str:
    s = re.sub(r"[\s\-ー－_]", "", unicodedata.normalize("NFKC", str(v or ""))).lower()
    return re.sub(r"^0+(?=\d)", "", s) if s.isdigit() else s


def normalize_email(v: object) -> str:
    return unicodedata.normalize("NFKC", str(v or "")).strip().lower()


def normalize_label(v: object) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(v or "")))


def application_key(member_no: object, email: object) -> str:
    value = normalize_member_no(member_no) + "|" + normalize_email(email)
    return hashlib.sha256(("qa-apply-v1\0" + value).encode("utf-8")).hexdigest()


def load_status_config(path: Path = STATUS_CONFIG) -> dict[str, list[str]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {k: [str(x) for x in raw.get(k, [])] for k in STATES}


def classify(label: object, conf: dict[str, list[str]]) -> str:
    n = normalize_label(label)
    if not n:
        return "unknown"
    for state in STATES:
        if n in {normalize_label(x) for x in conf.get(state, [])}:
            return state
    return "unknown"


def applied_on(v: object) -> str | None:
    """登録日時（例 2026/12/09 13:07:00、2026-12-09 13:07）→ 2026-12-09。読めなければ None。"""
    m = re.match(r"\s*(\d{4})[/\-.年](\d{1,2})[/\-.月](\d{1,2})", unicodedata.normalize("NFKC", str(v or "")))
    return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None


def entries_from_rows(rows: list[list[str]], conf: dict[str, list[str]]) -> dict:
    """見出し行（会員番号・メールアドレス・ステータス）を探して列を決め、行ごとのキーと振り分けを作る。
    同じキーが2行あれば後の行（下の行＝新しい申込）を使う。番号かメールの無い行は数えるだけ（skipped）。"""
    hi = next((i for i, r in enumerate(rows[:5]) if "会員番号" in [str(x).strip() for x in r]), None)
    if hi is None:
        raise SystemExit("見出し（会員番号）が見つかりません。シートの形が変わった可能性があります")
    head = [str(x).strip() for x in rows[hi]]
    try:
        i_no, i_mail, i_status = head.index("会員番号"), head.index("メールアドレス"), head.index("ステータス")
    except ValueError:
        raise SystemExit("見出し（会員番号・メールアドレス・ステータス）が見つかりません。シートの形が変わった可能性があります")
    i_date = head.index("登録日時") if "登録日時" in head else None
    by_key: dict[str, dict] = {}
    skipped = 0
    for r in rows[hi + 1:]:
        cell = lambda i: (r[i] if i is not None and i < len(r) else "")
        no, mail = normalize_member_no(cell(i_no)), normalize_email(cell(i_mail))
        if not no or "@" not in mail:
            if any(str(x).strip() for x in r):
                skipped += 1
            continue
        label = str(cell(i_status)).strip()[:LABEL_MAX]
        by_key[application_key(no, mail)] = {
            "key_hash": application_key(no, mail),
            "state": classify(label, conf),
            "status_label": label,
            "applied_on": applied_on(cell(i_date)),
        }
    return {"entries": list(by_key.values()), "skipped": skipped}


def _q(v: str | None) -> str:
    return "null" if v is None else "'" + str(v).replace("'", "''") + "'"


def sync_sql(entries: list[dict]) -> str:
    """1つの文で反映する。消えた行は消し、変わった行は更新。停止の日（inactive_since）はここで決める。"""
    for e in entries:
        assert re.fullmatch(r"[0-9a-f]{64}", e["key_hash"]) and e["state"] in STATES + ("unknown",)
        assert e["applied_on"] is None or re.fullmatch(r"\d{4}-\d{2}-\d{2}", e["applied_on"])
    values = ",".join(
        f"('{e['key_hash']}','{e['state']}',{_q(e['status_label'])},{_q(e['applied_on'])}::date)" for e in entries
    ) or "(null::text,null::text,null::text,null::date)"
    counts = {s: sum(1 for e in entries if e["state"] == s) for s in STATES + ("unknown",)}
    today = "(now() at time zone 'Asia/Tokyo')::date"
    return (
        f"with t(key_hash,state,status_label,applied_on) as (values {values}),"
        " src as (select * from t where key_hash is not null),"
        # 前回の状態（この文の中では書き換え前が見える）。今回新たに支払い済みになった行を数える（自動承認の差分の記録）
        " prev as (select key_hash,state from public.qa_application_entries),"
        " up as (insert into public.qa_application_entries as e (key_hash,state,status_label,applied_on,ever_paid,inactive_since)"
        f" select key_hash,state,status_label,applied_on,state='paid',case when state in ('withdrawn','unpaid') then {today} end from src"
        " on conflict (key_hash) do update set state=excluded.state, status_label=excluded.status_label, applied_on=excluded.applied_on,"
        " ever_paid = e.ever_paid or excluded.state='paid',"
        " inactive_since = case"
        "  when excluded.state='paid' then null"
        f"  when excluded.state in ('withdrawn','unpaid') then coalesce(e.inactive_since,{today})"
        "  else e.inactive_since end,"
        " updated_at = case when (e.state,e.status_label) is distinct from (excluded.state,excluded.status_label) then now() else e.updated_at end"
        " returning (xmax = 0) as inserted),"
        " del as (delete from public.qa_application_entries d where not exists (select 1 from src where src.key_hash=d.key_hash) returning 1),"
        f" meta as (insert into public.qa_application_meta(id,row_count,state_counts,synced_at) values (1,{len(entries)},'{json.dumps(counts)}'::jsonb,now())"
        " on conflict (id) do update set row_count=excluded.row_count, state_counts=excluded.state_counts, synced_at=excluded.synced_at returning 1)"
        " select (select count(*) from up where inserted) as added, (select count(*) from up where not inserted) as kept,"
        " (select count(*) from del) as removed, (select count(*) from meta) as meta,"
        " (select count(*) from src where src.state='paid' and not exists"
        "  (select 1 from prev where prev.key_hash=src.key_hash and prev.state='paid')) as newly_paid"
    )


def read_sheet() -> list[list[str]]:
    # シートの ID は公開リポに置かない（会員の個人情報が入るシートのため）。~/git-repos/.env.jarvis_private の
    # KAMIOOYA_APPLICATION_SHEET_ID から読む。
    sheet_id = (os.environ.get("KAMIOOYA_APPLICATION_SHEET_ID") or "").strip()
    if not sheet_id:
        raise SystemExit("KAMIOOYA_APPLICATION_SHEET_ID が未設定です（.env.jarvis_private）")
    sys.path.insert(0, str(REPO / "215_kamiooya" / "C1_cursor" / "westudy_common"))
    from google_workspace_auth import load_credentials  # estate アカウント
    from googleapiclient.discovery import build

    svc = build("sheets", "v4", credentials=load_credentials(), cache_discovery=False)
    meta = svc.spreadsheets().get(spreadsheetId=sheet_id, fields="sheets.properties(sheetId,title)").execute()
    title = meta["sheets"][0]["properties"]["title"]  # 1枚目（フォーム連携の行が入るシート）
    rng = "'" + title.replace("'", "''") + "'!A1:Z"
    return svc.spreadsheets().values().get(spreadsheetId=sheet_id, range=rng).execute().get("values", [])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="件数だけ表示して書かない")
    ap.add_argument("--allow-drop", action="store_true", help="前回より2割以上減っても反映する")
    ap.add_argument("--auto-approve", choices=("off", "dry-run", "on"),
                    help="取り込みの後の自動承認（既定は環境変数 KAMIOOYA_APPLICATION_AUTO_APPROVE、無ければ dry-run）")
    a = ap.parse_args()
    sys.path.insert(0, str(REPO / "scripts"))
    import kamiooya_qa_release as rel  # 同じ秘密情報ファイルと Management API を使う

    rel.load_env()
    r = entries_from_rows(read_sheet(), load_status_config())
    entries = r["entries"]
    counts = {s: sum(1 for e in entries if e["state"] == s) for s in STATES + ("unknown",)}
    print(f"申込シート: {len(entries)} 件（支払い済み {counts['paid']}・滞納 {counts['unpaid']}・退会 {counts['withdrawn']}・"
          f"空欄・想定外 {counts['unknown']}）／番号かメールが無い行 {r['skipped']} 件")
    import kamiooya_application_auto_approve as aa

    mode = aa.resolve_mode(a.auto_approve)
    states = {e["key_hash"]: e["state"] for e in entries}
    helpers = {"normalize_member_no": normalize_member_no, "normalize_email": normalize_email,
               "application_key": application_key}
    if a.dry_run:
        # 何も書かない。自動承認も試し（承認しない・メールを送らない）で件数だけ
        if mode != "off":
            helpers["flag"] = aa.load_flag(rel.mgmt_query)
            print(auto_approve_safely(aa, "dry-run", states, None, None, helpers))
        return 0
    prev = (rel.mgmt_query("select row_count from public.qa_application_meta where id=1") or [{}])
    prev_n = int((prev[0] if prev else {}).get("row_count") or 0)
    if not a.allow_drop and prev_n >= 10 and len(entries) < prev_n * 0.8:
        raise SystemExit(f"前回 {prev_n} 件から {len(entries)} 件に減ったため反映しません（確認後 --allow-drop）")
    out = (rel.mgmt_query(sync_sql(entries)) or [{}])[0]
    print(f"qa_application_entries を反映しました（追加 {out.get('added', '?')}・更新確認 {out.get('kept', '?')}・削除 {out.get('removed', '?')}）")
    if mode != "off":
        newly = out.get("newly_paid")
        print(auto_approve_safely(aa, mode, states, int(newly) if newly is not None else None, rel.mgmt_query, helpers))
    print(record_registrations_safely(aa, rel.mgmt_query))
    return 0


def record_registrations_safely(aa, q) -> str:
    """登録人数の今日の件数を残す（管理画面の推移、12/27）。失敗しても取り込み・自動承認は失敗にしない。"""
    try:
        import kamiooya_registration_daily as rd

        return rd.record(aa.Raimo((os.environ.get("RAIMO_AUTH_GATEWAY_SECRET") or "").strip()), q, application_key)
    except (Exception, SystemExit) as e:  # noqa: BLE001
        return f"登録人数の記録 失敗: {str(e)[:120]}"


def auto_approve_safely(aa, mode: str, states: dict, newly_paid, q, helpers: dict) -> str:
    """取り込みは済んでいるので、自動承認の失敗で取り込みを失敗にはしない（件数の行に「失敗」と書く。理由に個人情報は入れない）。"""
    from datetime import datetime, timezone

    helpers = {**helpers, "now_iso": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        import kamiooya_qa_release  # noqa: F401  （load_env 済みの環境から秘密を読む）

        raimo = aa.Raimo((os.environ.get("RAIMO_AUTH_GATEWAY_SECRET") or "").strip())
        return aa.run(mode, states, newly_paid, raimo, q, helpers)
    except (Exception, SystemExit) as e:  # noqa: BLE001
        return f"自動承認 失敗（{mode}）: {str(e)[:120]}"


if __name__ == "__main__":
    sys.exit(main())
