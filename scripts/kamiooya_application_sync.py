#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""神大家AIナビ: 申込シートを読み、自動承認・停止の判定用に Supabase へ反映する（案A、2026-12-09 第5回運営協議）。

読む物: オレンジフォーム連携の申込シート「【神大家AIナビ】ユーザー管理表」
  （12/9 に運営から共有。共有を受けた Google アカウントの token で読むだけ。シートには書かない）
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

  - シートの ID・token・鍵・パスの値は、画面にもログにも出さない

使い方（リポの直下で。Python は Google のライブラリが入った物。Mac は ~/selenium_env/venv/bin/python）:
  PY="${JARVIS_PYTHON:-python3}"
  "$PY" scripts/kamiooya_application_sync.py --check      # 設定の確認だけ（通信・書き込みなし）
  "$PY" scripts/kamiooya_application_sync.py --dry-run    # シートと承認待ちを読み、件数だけ表示（DB に書かない・承認もメールもしない）
  "$PY" scripts/kamiooya_application_sync.py              # ★本番。DB に反映し、モードが on なら承認してメールを送る
  --allow-drop            前回より2割以上減っても反映する（シートを見て確かめた後だけ）
  --auto-approve MODE     この回だけ自動承認のモードを変える（off / dry-run / on）
  --dry-run でも、token の期限が切れていれば更新してファイルに保存する。

設定（名前の一覧は config/personal.example.env。環境変数 → 秘密の .env の順。空の環境変数は「空」のまま扱う）:
  必須（値はどれも秘密）
    KAMIOOYA_APPLICATION_SHEET_ID        申込シートの ID（1枚目のタブの A〜Z 列を読む）
    SUPABASE_ACCESS_TOKEN                Supabase の Management API の鍵
    RAIMO_AUTH_GATEWAY_SECRET            承認待ちの一覧・承認・登録人数で使う鍵（32文字以上）
  任意
    KAMIOOYA_APPLICATION_AUTO_APPROVE    自動承認のモード（無ければ dry-run。本番の回は launchd の plist の値が優先）
    KURASHIFT_MAIL_TOKEN_DIR             Google の token（token_google_workspace_estate.json）の置き場。
                                         無ければ google_workspace_auth.py の既定（~/git-repos の 215 のマニュアルフォルダ）
    KAMIOOYA_APPLICATION_STATUS_CONFIG   ステータスの文言の表（無ければ config/kamiooya_application_status.json）
  環境変数だけを見る物（どれも任意）
    JARVIS_PRIVATE_ENV_FILE              秘密の .env の場所（無ければ ~/git-repos/.env.jarvis_private）
    KAMIOOYA_PROJECT_REF                 書き込む Supabase のプロジェクト（無ければ scripts/kamiooya_target.py の値）

画面（ブラウザ）:
  使わない（Selenium も使っていない。selenium_env は Python 環境の名前）。画面ロック中でも動く。
  Google の認可が切れた時も、ここではブラウザを開かずに失敗で終わる（launchd の中で同意の画面を待ち続けないため）。
  人が一度だけ 215_kamiooya/C1_cursor/westudy_common/google_workspace_setup.py を動かして認可し直す（既定の置き場に保存する）。

launchd（com.matsunoma.jarvis.kamiooya-application-sync）での動き方:
  毎時 :05 と起動時 → launchd/kamiooya_application_sync_runner.sh → scripts/kamiooya_application_runner.py → これ（引数なし）
  runner が通信待ち（最大5分）・専用 worktree の main への追従・やり直し・復旧通知を受け持つ
  （docs/申込シート取り込み_通信待ち_20261229.md）。runner はこの出力の「申込シート: N 件」「反映しました」
  「自動承認」「登録人数の記録」の行と終了コードで成否を見るので、文言を変える時は runner も直す。

終了コード: 0 済んだ（自動承認・登録人数の記録だけの失敗は「失敗」の行を出して 0）・--check で不足なし
  1 設定の不足・シートの形の変化・行の減り過ぎ・通信の失敗・--check で不足あり／2 引数の誤り

テスト: python3 -m unittest scripts/tests/test_kamiooya_application_sync.py（通信・本物の設定なし）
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
WESTUDY_COMMON = REPO / "215_kamiooya" / "C1_cursor" / "westudy_common"
SHEET_ENV = "KAMIOOYA_APPLICATION_SHEET_ID"
TOKEN_DIR_ENV = "KURASHIFT_MAIL_TOKEN_DIR"
STATUS_CONFIG_ENV = "KAMIOOYA_APPLICATION_STATUS_CONFIG"
ENV_FILE_ENV = "JARVIS_PRIVATE_ENV_FILE"
GATEWAY_SECRET_ENV = "RAIMO_AUTH_GATEWAY_SECRET"
DROP_MIN_ROWS, DROP_RATIO = 10, 0.8  # 前回が10件以上で、その8割を下回ったら反映しない


def env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def status_config_path() -> Path:
    raw = env(STATUS_CONFIG_ENV)
    return Path(raw).expanduser() if raw else STATUS_CONFIG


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


def load_status_config(path: Path | None = None) -> dict[str, list[str]]:
    raw = json.loads((path or status_config_path()).read_text(encoding="utf-8"))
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
    counts = state_counts(entries)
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


def dropped_too_much(prev_n: int, now_n: int) -> bool:
    return prev_n >= DROP_MIN_ROWS and now_n < prev_n * DROP_RATIO


def state_counts(entries: list[dict]) -> dict[str, int]:
    return {s: sum(1 for e in entries if e["state"] == s) for s in STATES + ("unknown",)}


def load_private_env(rel) -> None:
    """秘密の .env を環境変数へ（既にある環境変数が優先）。場所は JARVIS_PRIVATE_ENV_FILE で変えられる。"""
    raw = env(ENV_FILE_ENV)
    if raw:
        rel.ENV_FILE = Path(raw).expanduser()
    if not rel.ENV_FILE.is_file():
        raise SystemExit(f"秘密の .env が見つかりません（{ENV_FILE_ENV} で場所を指定できます）")
    rel.load_env()


def google_auth_module():
    if str(WESTUDY_COMMON) not in sys.path:
        sys.path.insert(0, str(WESTUDY_COMMON))
    import google_workspace_auth

    return google_workspace_auth


def google_token_path(gwa) -> Path:
    raw = env(TOKEN_DIR_ENV)
    return Path(raw).expanduser() / gwa.TOKEN_PATH.name if raw else gwa.TOKEN_PATH


class _NoBrowser:
    """google_workspace_auth の同意画面の代わり。launchd の中でブラウザを開いて待ち続けないように、ここで止める。"""

    @staticmethod
    def from_client_secrets_file(*_args, **_kwargs):
        raise SystemExit("Google の token が使えません（通信できないか、認可が切れています）。続く時は人が "
                         "westudy_common/google_workspace_setup.py で認可し直してください")


def load_google_credentials(gwa=None):
    """token を読み、期限切れなら更新する（保存も共通部品のまま）。同意画面が要る時は開かずに失敗にする。"""
    gwa = gwa or google_auth_module()
    path = google_token_path(gwa)
    if not path.is_file():
        raise SystemExit(f"Google の token（{path.name}）が見つかりません（置き場は {TOKEN_DIR_ENV} で変えられます）")
    original = gwa.InstalledAppFlow
    gwa.InstalledAppFlow = _NoBrowser
    try:
        return gwa.load_credentials(token_path=path)
    finally:
        gwa.InstalledAppFlow = original


def read_sheet() -> list[list[str]]:
    # シートの ID は公開リポに置かない（会員の個人情報が入るシートのため）。秘密の .env から読む。
    sheet_id = env(SHEET_ENV)
    if not sheet_id:
        raise SystemExit(f"{SHEET_ENV} が未設定です（.env.jarvis_private）")
    credentials = load_google_credentials()
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    svc = build("sheets", "v4", credentials=credentials, cache_discovery=False)
    try:
        meta = svc.spreadsheets().get(spreadsheetId=sheet_id, fields="sheets.properties(sheetId,title)").execute()
        title = meta["sheets"][0]["properties"]["title"]  # 1枚目（フォーム連携の行が入るシート）
        rng = "'" + title.replace("'", "''") + "'!A1:Z"
        return svc.spreadsheets().values().get(spreadsheetId=sheet_id, range=rng).execute().get("values", [])
    except HttpError as e:
        # 元の例外の文には URL（シートの ID）が入るので、番号だけにする
        raise SystemExit(f"申込シートを読めません（HTTP {e.resp.status}）") from None


def check() -> int:
    """設定の確認だけ。通信・書き込みをしない。設定の値と置き場は表示しない。"""
    bad = 0

    def row(ok: bool, name: str, note: str = "") -> None:
        nonlocal bad
        bad += not ok
        print(f"{'OK' if ok else 'NG'} {name}" + (f": {note}" if note else ""))

    import kamiooya_application_auto_approve as aa
    import kamiooya_qa_release as rel

    try:
        load_private_env(rel)
        row(True, "秘密の .env")
    except SystemExit as e:
        row(False, "秘密の .env", str(e))
    for name in (SHEET_ENV, "SUPABASE_ACCESS_TOKEN"):
        row(bool(env(name)), name, "" if env(name) else "未設定")
    ok = len(env(GATEWAY_SECRET_ENV)) >= 32
    row(ok, GATEWAY_SECRET_ENV, "" if ok else "未設定か短い（32文字以上）")
    try:
        row(True, "自動承認のモード", aa.resolve_mode(None) + "（launchd の回は plist の値が優先）")
    except SystemExit:
        row(False, "自動承認のモード", f"{'/'.join(aa.MODES)} のどれかにする")
    try:
        conf = load_status_config()
        empty = [s for s in STATES if not conf[s]]
        row(not empty, "ステータスの文言の表", f"文言が無い: {'・'.join(empty)}" if empty else "")
    except (OSError, ValueError, AttributeError, TypeError):
        row(False, "ステータスの文言の表", "読めない")
    try:
        import googleapiclient.discovery  # noqa: F401

        gwa = google_auth_module()
        row(True, "Google のライブラリ")
    except ImportError:
        row(False, "Google のライブラリ", "この Python に入っていない")
    else:
        path = google_token_path(gwa)
        try:
            ok = bool(json.loads(path.read_text(encoding="utf-8")).get("refresh_token"))
            row(ok, path.name, "有効かは通信しないと分からない" if ok else "refresh_token が無い（認可し直す）")
        except (OSError, ValueError, AttributeError):
            row(False, path.name, "無いか読めない")
    print(f"--check 不足 {bad} 件")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="設定の確認だけ（通信・書き込みなし）")
    ap.add_argument("--dry-run", action="store_true", help="件数だけ表示して書かない")
    ap.add_argument("--allow-drop", action="store_true", help="前回より2割以上減っても反映する")
    ap.add_argument("--auto-approve", choices=("off", "dry-run", "on"),
                    help="取り込みの後の自動承認（既定は環境変数 KAMIOOYA_APPLICATION_AUTO_APPROVE、無ければ dry-run）")
    a = ap.parse_args()
    if a.check and (a.dry_run or a.allow_drop or a.auto_approve):
        ap.error("--check は他の引数と一緒に使えません")
    sys.path.insert(0, str(REPO / "scripts"))
    if a.check:
        return check()
    import kamiooya_qa_release as rel  # 同じ秘密情報ファイルと Management API を使う

    load_private_env(rel)
    r = entries_from_rows(read_sheet(), load_status_config())
    entries = r["entries"]
    counts = state_counts(entries)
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
    if not a.allow_drop and dropped_too_much(prev_n, len(entries)):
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

        return rd.record(aa.Raimo(env(GATEWAY_SECRET_ENV)), q, application_key)
    except (Exception, SystemExit) as e:  # noqa: BLE001
        return f"登録人数の記録 失敗: {str(e)[:120]}"


def auto_approve_safely(aa, mode: str, states: dict, newly_paid, q, helpers: dict) -> str:
    """取り込みは済んでいるので、自動承認の失敗で取り込みを失敗にはしない（件数の行に「失敗」と書く。理由に個人情報は入れない）。"""
    from datetime import datetime, timezone

    helpers = {**helpers, "now_iso": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        import kamiooya_qa_release  # noqa: F401  （load_env 済みの環境から秘密を読む）

        raimo = aa.Raimo(env(GATEWAY_SECRET_ENV))
        return aa.run(mode, states, newly_paid, raimo, q, helpers)
    except (Exception, SystemExit) as e:  # noqa: BLE001
        return f"自動承認 失敗（{mode}）: {str(e)[:120]}"


if __name__ == "__main__":
    sys.exit(main())
