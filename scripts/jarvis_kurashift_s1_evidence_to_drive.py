#!/usr/bin/env python3
"""Grok調査メール（S1）の添付を証憑フォルダへ保存し、案件の添付の記録（kurashift_re_deal_attachments）に足す。

何をする物か:
  KURASHIFT の案件（Supabase の kurashift_re_deals）のうち、Grok調査メールから入った物について、元のメールの
  画像・PDF を Gmail から取り、証憑フォルダ（OneDrive／Google Drive の同期フォルダ）と手元の写しに保存する。
  続けて Drive API でも Google Drive に上げ、画面から開くリンクを記録する。Supabase にはファイルの中身を置かない。
  AI は呼ばない。設計: docs/KURASHIFT_S1問合せ証憑_Drive_20260825.md

使い方（token のあるリポの checkout で。Google API・supabase・PyYAML の入った Python を使う）:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_s1_evidence_to_drive.py --check                    # 設定の確認だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_s1_evidence_to_drive.py --poll-recent --dry-run    # 予定を見るだけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_s1_evidence_to_drive.py --deal-id <uuid>           # ★1件を保存する
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_s1_evidence_to_drive.py --poll-recent              # ★最近の案件を保存する
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_s1_evidence_to_drive.py --verify-drive-api         # ★試しに上げて消す

書き込みの有無:
  --check             通信も書き込みもしない
  --dry-run           案件とメールを読んで、保存する予定のファイルを出すだけ
  --deal-id／--poll-recent
                      ★--dry-run が無ければ本当に保存し、Drive に上げ、記録を足す。記録済みの添付は飛ばす。
                      --poll-recent は更新の新しい順に --limit 件（既定 30）。両方付けると --deal-id だけ動く
  --verify-drive-api  ★--dry-run は効かない。小さな画像を1つ Drive に上げて消す
  同じメールに同じ名前の添付が2つある時は、1つ目だけを保存する。

設定（値はリポに書かない。名前の一覧は config/personal.example.env）:
  環境変数だけを見る物（上の source で入る）:
  JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY   --check・--verify-drive-api 以外で必須
  KURASHIFT_EVIDENCE_DRIVE_API_DISABLE                    1 で Drive API の分を止め、フォルダへの保存だけにする（任意）
  環境変数 → .env.jarvis_private の順に読む物（どれも任意。jarvis_personal_config.py）:
  KURASHIFT_INQUIRY_EVIDENCE_ROOT   証憑フォルダ。無ければ、中に「230_物件調査」がある同期フォルダを
      OneDrive → GMAIL_ADMIN_EMAIL の Google Drive（この設定も無ければ GoogleDrive-*）の順に探す。
      見つからない時・候補が2つ以上ある時は、違う場所に書かないように止まる
  KURASHIFT_MAIL_TOKEN_DIR          Gmail の token の置き場（既定 このリポの 215 のマニュアルフォルダ）

秘密の読み方:
  Gmail は token_estate.json、Drive は token_drive_admin_write.json（置き場は 215 のマニュアルフォルダに固定。
  jarvis_kurashift_evidence_gdrive.py）。公開リポに入れない。鍵・token の値は表示しない。
  標準出力には添付のファイル名・案件の id が出るので、公開の場所に貼らない。

画面（ブラウザ）:
  使わない。Gmail・Drive の API と Supabase だけなので、画面なし・画面ロック中でも動く（selenium_env は共用の Python
  環境の名前で、Selenium は使わず、headless の切り替えも要らない）。Drive の token が使えない時は、同意の画面を
  開いて待たずに、何も保存しないで止まる（次に動かした時に取り直せる）。token の再認可だけは本人の画面での同意が要る。
  --verify-drive-api は、token が使えないとその同意の画面を開く（本人が画面の前にいる時だけ使う）。

終了コード:
  0 最後まで動いた（保存する物が無い時も 0）／1 設定・token・置き場・案件が無い、通信の失敗、--check で不足あり／
  2 何をするか指定が無い・引数の誤り

呼び出し元: jarvis_morning_mac_refresh.py（朝の Mac 更新。失敗しても朝の更新は続く）
テスト: scripts/tests/test_jarvis_kurashift_s1_evidence_to_drive.py（ネット・本物の token なし。アップロードしない）

使用アカウント: estate / Gmail API、admin / Google Drive API
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
LOCAL_MIRROR = REPO / ".jarvis_state" / "kurashift_re_deal_attachments"

sys.path.insert(0, str(REPO / "scripts"))
from jarvis_kurashift_evidence_gdrive import (  # noqa: E402
    SCOPES as DRIVE_SCOPES,
    TOKEN_WRITE as DRIVE_TOKEN,
    drive_api_disabled,
    upload_evidence_file,
    verify_drive_api,
)
from jarvis_kurashift_re_deal_pdf_fetch import (  # noqa: E402
    attachments_table_ok,
    collect_attachment_parts,
    existing_keys,
    sanitize_filename,
)
from jarvis_kurashift_re_inquiry import (  # noqa: E402
    ESTATE_TOKEN,
    TOKEN_DIR_ENV,
    get_deal,
    gmail_for_account,
    header_map,
    missing_supabase_message,
    sb_client,
    token_dir,
)
from jarvis_personal_config import personal_value  # noqa: E402

EVIDENCE_ROOT_ENV = "KURASHIFT_INQUIRY_EVIDENCE_ROOT"
GDRIVE_ACCOUNT_ENV = "GMAIL_ADMIN_EMAIL"
EVIDENCE_REL = Path("230_物件調査/KURASHIFT_問合せ証憑")


def setting(name: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む。"""
    try:
        return personal_value(name).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        return (os.environ.get(name) or "").strip()


def evidence_root() -> Path:
    """証憑フォルダ。設定 → OneDrive → Google Drive。1つに決まらなければ止まる（書き込み先なので推測しない）。"""
    raw = setting(EVIDENCE_ROOT_ENV)
    if raw:
        return Path(raw).expanduser()
    cloud = Path.home() / "Library" / "CloudStorage"
    account = setting(GDRIVE_ACCOUNT_ENV)
    gdrives = [cloud / f"GoogleDrive-{account}"] if account else sorted(cloud.glob("GoogleDrive-*"))
    for label, drives in (
        ("OneDrive", sorted(cloud.glob("OneDrive-*"))),
        ("Google Drive", [d / "マイドライブ" for d in gdrives]),
    ):
        found = [d / EVIDENCE_REL for d in drives if (d / EVIDENCE_REL).parent.is_dir()]
        if len(found) > 1:
            raise SystemExit(f"証憑フォルダの候補が {label} に {len(found)} つあります。{EVIDENCE_ROOT_ENV} で決めてください")
        if found:
            return found[0]
    raise SystemExit(f"証憑フォルダの置き場が見つかりません（{EVIDENCE_ROOT_ENV} で入れる）")


def token_problem(path: Path) -> str:
    """token のファイルだけを見る。使えそうなら空（通信しない。値は出さない）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        # Credentials.from_authorized_user_file が求める項目
        lacking = [k for k in ("refresh_token", "client_id", "client_secret") if not data.get(k)]
    except FileNotFoundError:
        return "が無い"
    except (OSError, ValueError, AttributeError):
        return "を読めない"
    return f"に {'・'.join(lacking)} が無い（再認可が要る）" if lacking else ""


def require_drive_token() -> None:
    """Drive の token が使えなければ止まる。upload_evidence_file に進むと、同意の画面を開いて待ってしまうため。"""
    problem = token_problem(DRIVE_TOKEN)
    if not problem:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from jarvis_google_token_save import save_creds_keep_scopes

        try:
            creds = Credentials.from_authorized_user_file(str(DRIVE_TOKEN), DRIVE_SCOPES)
            if not creds.valid:
                creds.refresh(Request())
                save_creds_keep_scopes(DRIVE_TOKEN, creds)
        except Exception as e:
            problem = f"を更新できない（{type(e).__name__}。通信の失敗か、再認可が要る）"
    if problem:
        raise SystemExit(
            f"Drive の token が使えません: {DRIVE_TOKEN.name} {problem}。"
            "フォルダへの保存だけでよければ KURASHIFT_EVIDENCE_DRIVE_API_DISABLE=1"
        )


def open_url_for(path: Path) -> str:
    """Finder / browser 向け。file URL。"""
    return path.resolve().as_uri()


def is_evidence_filename(fn: str, mime: str) -> bool:
    low = (fn or "").lower()
    m = (mime or "").lower()
    if low.endswith((".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic")):
        return True
    if any(x in m for x in ("pdf", "image/", "jpeg", "png")):
        return True
    return False


def fetch_evidence_for_deal(
    sb: Any,
    deal: dict[str, Any],
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    deal_id = str(deal["id"])
    sj = deal.get("summary_json") if isinstance(deal.get("summary_json"), dict) else {}
    gmail_id = sj.get("gmail_id") or sj.get("s1_gmail_id")
    if not gmail_id:
        return {"ok": True, "deal_id": deal_id, "skipped": "no_gmail_id", "saved": 0}

    svc = gmail_for_account("estate")
    full = (
        svc.users()
        .messages()
        .get(userId="me", id=str(gmail_id), format="full")
        .execute()
    )
    payload = full.get("payload") or {}
    hm = header_map(payload.get("headers") or [])
    subject = hm.get("subject") or ""
    if "[Grok調査]" not in subject and "[Grok調査証憑]" not in subject:
        # still allow if deal source is mail_grok
        if deal.get("source") != "mail_grok":
            return {
                "ok": True,
                "deal_id": deal_id,
                "skipped": "not_grok_subject",
                "saved": 0,
            }

    seen = existing_keys(sb, deal_id)
    root = evidence_root() / deal_id
    mirror = LOCAL_MIRROR / deal_id
    saved = 0
    parts = collect_attachment_parts(payload)
    if not parts:
        return {"ok": True, "deal_id": deal_id, "skipped": "no_attachments", "saved": 0}

    for part in parts:
        fn = part["filename"]
        mime = part.get("mimeType") or ""
        if not is_evidence_filename(fn, mime):
            continue
        mid = str(gmail_id)
        key = (mid, fn)
        if key in seen:
            continue
        if dry_run:
            print(f"  dry-run would save {fn} → {deal_id}/{sanitize_filename(fn)}")
            saved += 1
            continue
        if not saved and not drive_api_disabled():
            require_drive_token()

        att = (
            svc.users()
            .messages()
            .attachments()
            .get(userId="me", messageId=mid, id=part["attachmentId"])
            .execute()
        )
        raw = (att.get("data") or "").replace("-", "+").replace("_", "/")
        buf = base64.b64decode(raw)
        safe = sanitize_filename(fn)
        root.mkdir(parents=True, exist_ok=True)
        mirror.mkdir(parents=True, exist_ok=True)
        dest = root / safe
        if dest.exists():
            dest = root / f"{dest.stem}_{mid[:8]}{dest.suffix}"
        dest.write_bytes(buf)
        mirror_path = mirror / dest.name
        mirror_path.write_bytes(buf)

        rel_mirror = str(mirror_path.relative_to(REPO))
        payload: dict[str, Any] = {
            "kind": "s1_evidence",
            "evidence_dir": str(dest),
            "open_url": open_url_for(dest),
            "account": "estate",
            "subject": subject[:200],
        }
        if not drive_api_disabled():
            up = upload_evidence_file(dest, deal_id, dry_run=dry_run)
            if up.get("drive_web_view_link"):
                payload["drive_web_view_link"] = up["drive_web_view_link"]
                payload["drive_file_id"] = up.get("drive_file_id")
                payload["open_url"] = up["drive_web_view_link"]
            elif up.get("skipped"):
                payload["drive_api"] = up["skipped"]
            elif up.get("error"):
                payload["drive_api_error"] = str(up["error"])[:200]
                print(f"  drive-api warn: {up.get('error')}", file=sys.stderr)
        row = {
            "deal_id": deal_id,
            "gmail_id": mid,
            "filename": fn,
            "mime_type": mime or "application/octet-stream",
            "size_bytes": len(buf),
            "storage_path": rel_mirror,
            "payload": payload,
        }
        if attachments_table_ok(sb):
            try:
                sb.table("kurashift_re_deal_attachments").insert(row).execute()
            except Exception as e:
                if "duplicate" not in str(e).lower() and "23505" not in str(e):
                    raise
        seen.add(key)
        saved += 1
        print(f"  saved {fn} → {deal_id}/{dest.name}")

    return {"ok": True, "deal_id": deal_id, "saved": saved}


def poll_recent(sb: Any, *, limit: int, dry_run: bool) -> dict[str, Any]:
    resp = (
        sb.table("kurashift_re_deals")
        .select("id, title, source, summary_json")
        .eq("source", "mail_grok")
        .order("updated_at", desc=True)
        .limit(limit)
        .execute()
    )
    total = 0
    for deal in resp.data or []:
        r = fetch_evidence_for_deal(sb, deal, dry_run=dry_run)
        total += int(r.get("saved") or 0)
        if r.get("skipped"):
            print(f"# {deal.get('id')}: skip {r.get('skipped')}")
    return {"ok": True, "saved": total, "scanned": len(resp.data or [])}


def check() -> int:
    """設定・token・証憑フォルダだけを見る（通信・書き込みなし。値は出さない）。"""
    ok = True

    problem = missing_supabase_message()
    print(f"NG Supabase: {problem}" if problem else "OK Supabase: 設定あり（つながるかは実行時に分かる）")
    ok = ok and not problem

    tokens = [("Gmail", token_dir() / ESTATE_TOKEN, f"（置き場は {TOKEN_DIR_ENV} で変えられる）")]
    if drive_api_disabled():
        print("-- Drive の token: 見ない（KURASHIFT_EVIDENCE_DRIVE_API_DISABLE で止めている）")
    else:
        tokens.append(("Drive", DRIVE_TOKEN, ""))
    for label, path, hint in tokens:
        problem = token_problem(path)
        print(f"NG {label} の token: {path.name} {problem}{hint}" if problem
              else f"OK {label} の token: {path.name}（有効かどうかは実行時に分かる）")
        ok = ok and not problem

    try:
        root = evidence_root()
        problem = "" if root.is_dir() or root.parent.is_dir() else f"{EVIDENCE_ROOT_ENV} の場所が無い"
    except SystemExit as e:
        problem = str(e)
    print(f"NG 証憑フォルダ: {problem}" if problem else "OK 証憑フォルダ: あり")
    ok = ok and not problem
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Grok調査メールの添付を証憑フォルダと Drive へ保存（詳しい使い方はファイル先頭の説明）"
    )
    ap.add_argument("--check", action="store_true", help="設定・token・置き場の確認だけ（通信・書き込みなし）")
    ap.add_argument("--deal-id", default="", help="案件の id（1件だけ保存）")
    ap.add_argument("--poll-recent", action="store_true", help="最近の Grok調査の案件をまとめて保存")
    ap.add_argument("--limit", type=int, default=30, help="--poll-recent で見る件数（既定 30）")
    ap.add_argument("--dry-run", action="store_true", help="予定を出すだけ（保存・アップロード・記録なし）")
    ap.add_argument(
        "--verify-drive-api",
        action="store_true",
        help="小さな画像を Drive に上げて消す（★本当に書き込む。--dry-run は効かない）",
    )
    args = ap.parse_args()

    if args.check:
        return check()

    if args.verify_drive_api:
        r = verify_drive_api()
        print(r)
        return 0 if r.get("ok") else 1

    if not args.deal_id and not args.poll_recent:
        ap.print_help()
        return 2
    evidence_root()  # 置き場が決まらなければ、読みに行く前に止まる
    sb = sb_client()
    if args.deal_id:
        deal = get_deal(sb, args.deal_id.strip())
        if not deal:
            print("deal not found", file=sys.stderr)
            return 1
        r = fetch_evidence_for_deal(sb, deal, dry_run=args.dry_run)
        print(r)
        return 0 if r.get("ok") else 1
    r = poll_recent(sb, limit=args.limit, dry_run=args.dry_run)
    print(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
