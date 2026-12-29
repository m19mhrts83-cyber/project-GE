#!/usr/bin/env python3
"""千三つ — 不動産会社への第一問い合わせ（From=estate）／返信取込／運営相談パック。

何をする物か:
  KURASHIFT の案件（Supabase の kurashift_re_deals）1件について、第一問い合わせの文面を作り、人の確認後に Gmail で送る。
  送った後は、そのスレッドの返信を案件へ取り込み、運営への相談文（相談パック）もまとめる。AI は呼ばない。
  対外送信は UI 確認後のジョブのみ（取込時は送らない）。

使い方（リポの checkout で。Google API と supabase の入った Python を使う）:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_inquiry.py --check                      # 設定と token の確認だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_inquiry.py --preview-deal-id <uuid>     # 文面を見るだけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_inquiry.py --send-deal-id <uuid> --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_inquiry.py --send-deal-id <uuid> --to 'agent@example.com' --i-confirm-send  # ★本当に送る
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_inquiry.py --poll-replies --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_inquiry.py --poll-replies               # ★返信の取込と既読付け
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_re_inquiry.py --build-ops-pack --deal-id <uuid>

書き込みの有無（どれか1つを選ぶ）:
  --check            通信も書き込みもしない
  --preview-deal-id  案件を読んで文面を出すだけ
  --send-deal-id     --i-confirm-send か --dry-run が無ければ何もせず終了コード 1。両方付けると --dry-run が勝つ（送らない）
  --poll-replies     返信を案件へ書き、読んだスレッドを既読にし、添付 PDF の保存と項目の抜き出しも続ける。
                     --deal-id で1件に絞れる。--dry-run は読むだけ
  --build-ops-pack   ★--dry-run は効かない。相談（kurashift_consultations）を1件作り、案件に下書きを書く

設定（値はリポに書かない。名前の一覧は config/personal.example.env）:
  環境変数だけを見る物（上の source で入る）:
  JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY
      --check 以外で必須。無ければ、足りない名前を出して終了コード 1 で止まる
  PERSONAL_NAME                             文面の署名（estate から送る時）。無い時は COMPANY_NAME・REPRESENTATIVE_NAME
  INQUIRY_GROK_HANDOFF_TO／PERSONAL_EMAIL   仲介のメールが分からない案件で、調査を頼む先（前が優先）。
      ★ほかの人が使う時は必ず入れる（どちらも無いと jarvis_kurashift_re_inquiry_channel.py の既定の宛先になる）
  JARVIS_INQUIRY_SEND_STOP                  1 で送信を全部止める（任意）
  JARVIS_INQUIRY_311_DISABLE                1 で送信前の点検 311 を飛ばす（任意。普段は使わない）
  環境変数 → .env.jarvis_private の順に読む物（任意。jarvis_personal_config.py）:
  KURASHIFT_MAIL_TOKEN_DIR                  Gmail の token の置き場（既定 このリポの 215 のマニュアルフォルダ）
  GMAIL_ADMIN_EMAIL・GMAIL_ESTATE_EMAIL     送信記録に残す送信元。無ければ空で残す
  文面・送信元の箱・運営の Notion の URL は config/kurashift_re_inquiry_template.yaml（KURASHIFT の画面と共用）。

秘密の読み方:
  Gmail の token は token_estate.json（主）と token_livingsupport.json（admin）。公開リポに入れない。
  期限切れならその場で更新して使う（ファイルへは書き戻さない）。鍵・token の値は表示しない。
  標準出力には宛先・件名・文面が出るので、公開の場所に貼らない。
  既存 admin スレッドは poll 時 payload.account=mail_admin で admin token にフォールバック。

画面（ブラウザ）:
  使わない。Gmail API と Supabase だけなので、launchd・SSH・GitHub Actions・画面ロック中でも動く（selenium_env は
  共用の Python 環境の名前で、Selenium は使わず、headless の切り替えも要らない）。token の再認可だけは本人の画面での
  同意が要り、このスクリプトはしない（案内: jarvis_gmail_token_health.py）。

終了コード:
  0 最後まで動いた（送信済みで飛ばした時、--poll-replies で一部のスレッドや片方の箱を読めない時も 0。件数は failed_threads）／
  1 Supabase の設定が無い・送信を止めた、または失敗した・案件が無い・例外・--check で不足あり／
  2 --poll-replies で Gmail の token がどちらも無い（何も書かずに止まる）・何をするか指定が無い・引数の誤り
  結果は標準出力の「KURASHIFT_RESULT:」の行に JSON で出る。

呼び出し元: jarvis_kurashift_job_worker.py・jarvis_property_gate_511.py・朝の Mac 更新・GHA（kurashift-re-daily-inquiry）。
  関数は jarvis_inquiry_reminder.py・jarvis_kurashift_re_deal_pdf_fetch.py なども使う
テスト: scripts/tests/test_jarvis_kurashift_re_inquiry.py ほか（ネット・本物の token なし。送信しない）

使用アカウント: estate（主） + admin（既存スレッド） / Gmail API
"""
from __future__ import annotations

from jarvis_mail_archive import apply_archive_bcc

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from email.mime.text import MIMEText
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any

import yaml
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
TEMPLATE_PATH = REPO / "config" / "kurashift_re_inquiry_template.yaml"
SUPABASE_ENVS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
# 物件紹介メールの取込（jarvis_kurashift_property_mail_match.py）と同じ名前。無ければ MANUAL
TOKEN_DIR_ENV = "KURASHIFT_MAIL_TOKEN_DIR"
GATE_311 = REPO / "scripts" / "jarvis_send_gate_311.py"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]
ADMIN_TOKEN = "token_livingsupport.json"
ESTATE_TOKEN = "token_estate.json"
# 送信元の控え（DB の送信記録の from_email）。値は config/personal.example.env の
# GMAIL_ADMIN_EMAIL / GMAIL_ESTATE_EMAIL（環境変数 → .env.jarvis_private）。未設定なら空（送信そのものは Gmail の認可で決まる）
ACCOUNT_EMAIL_KEYS = {
    "admin": "GMAIL_ADMIN_EMAIL",
    "estate": "GMAIL_ESTATE_EMAIL",
}
ACCOUNT_PAYLOAD = {
    "admin": "mail_admin",
    "estate": "mail_estate",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def missing_supabase_message() -> str:
    """足りない設定の名前だけを知らせる文（値は出さない）。そろっていれば空。"""
    missing = [name for name in SUPABASE_ENVS if not os.environ.get(name)]
    if not missing:
        return ""
    return (
        f"設定が足りません: {'・'.join(missing)}（.env.jarvis_private に書き、"
        "set -a && source .env.jarvis_private && set +a をしてから動かしてください）"
    )


def sb_client() -> Any:
    problem = missing_supabase_message()
    if problem:
        raise SystemExit(problem)
    from supabase import create_client

    return create_client(*(os.environ[name] for name in SUPABASE_ENVS))


def load_template() -> dict[str, Any]:
    return yaml.safe_load(TEMPLATE_PATH.read_text(encoding="utf-8")) or {}


def _run_inquiry_311_gate(
    *, to_email: str, subject: str, body: str
) -> dict[str, Any]:
    """311 ルールエンジン（LLMなし）。OK なら ok=True。無効化可。"""
    if os.environ.get("JARVIS_INQUIRY_311_DISABLE", "").strip() in (
        "1",
        "true",
        "yes",
    ):
        return {"ok": True, "skipped": "disabled"}
    if not GATE_311.is_file():
        return {"ok": True, "skipped": "gate_script_missing"}
    py = sys.executable
    draft_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix="_inquiry_311.txt",
            delete=False,
        ) as fh:
            fh.write(f"To: {to_email}\n")
            fh.write(f"件名: {subject}\n\n")
            fh.write(body or "")
            fh.write("\n")
            draft_path = fh.name
        cmd = [
            py,
            str(GATE_311),
            "--draft",
            draft_path,
            "--source",
            "kurashift_inquiry",
            "--resolved-to",
            to_email,
            "--dry-run",
        ]
        proc = subprocess.run(
            cmd, capture_output=True, text=True, cwd=str(REPO), timeout=90
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        overall = "OK" if proc.returncode == 0 else "NG"
        reason = ""
        for line in out.splitlines():
            if line.startswith("reason="):
                reason = line[len("reason=") :].strip()
            if line.startswith("overall="):
                overall = line[len("overall=") :].strip() or overall
        # OK（exit 0 かつ overall=OK）だけ通す。要確認（REVIEW・exit 11）は NG と同じく送らない。
        if proc.returncode == 0 and overall.upper() == "OK":
            return {"ok": True, "overall": "OK"}
        # Slack 通知（NG 時のみ・失敗しても送信は止める）
        try:
            subprocess.run(
                [
                    py,
                    str(REPO / "scripts" / "jarvis_slack_webhook_post.py"),
                    "--channel",
                    "consult",
                    "--username",
                    "311 送信前品質",
                    "--agent",
                    "311",
                    "--text",
                    (
                        f"【相談】311 送信前品質｜物件問合せ {'要確認' if overall.upper() == 'REVIEW' else 'NG'}\n"
                        f"- To: {to_email}\n"
                        f"- 件名: {subject[:80]}\n"
                        f"- 理由: {reason or overall}\n"
                        "- 次: 人判断のみ\n"
                        "担当メモ: kurashift first_inquiry を止めた\n"
                        "橋渡し: To／本文を直してから再 Yes"
                    ),
                ],
                capture_output=True,
                text=True,
                cwd=str(REPO),
                timeout=30,
            )
        except Exception:
            pass
        return {
            "ok": False,
            "overall": overall,
            "reason": reason or f"exit={proc.returncode}",
            "log_tail": out[-800:],
        }
    except Exception as e:
        # ゲート自体の障害で送信を止めすぎない（誤送より到達性を優先したい場合は厳格化可）
        return {"ok": True, "skipped": f"gate_error:{type(e).__name__}"}
    finally:
        if draft_path:
            try:
                Path(draft_path).unlink(missing_ok=True)
            except Exception:
                pass


def _token_name_for_account(account: str) -> str:
    acct = (account or "").strip().lower()
    if acct == "admin":
        return ADMIN_TOKEN
    if acct == "estate":
        return ESTATE_TOKEN
    tmpl = load_template()
    return str(tmpl.get("from_token") or ESTATE_TOKEN)


def token_dir() -> Path:
    from jarvis_personal_config import personal_value

    try:
        raw = personal_value(TOKEN_DIR_ENV).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        raw = (os.environ.get(TOKEN_DIR_ENV) or "").strip()
    return Path(raw).expanduser() if raw else MANUAL


def gmail_for_account(account: str):
    token_name = _token_name_for_account(account)
    path = token_dir() / token_name
    if not path.is_file():
        raise FileNotFoundError(f"Gmail の token が無い: {token_name}（置き場は {TOKEN_DIR_ENV} で変えられる）")
    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _token_problem(name: str) -> str:
    try:
        data = json.loads((token_dir() / name).read_text(encoding="utf-8"))
        # Credentials.from_authorized_user_file が求める項目
        lacking = [k for k in ("refresh_token", "client_id", "client_secret") if not data.get(k)]
    except FileNotFoundError:
        return f"が無い（置き場は {TOKEN_DIR_ENV} で変えられる）"
    except (OSError, ValueError, AttributeError):
        return "を読めない"
    return f"に {'・'.join(lacking)} が無い（再認可が要る）" if lacking else ""


def check() -> int:
    """設定と token のファイルだけを見る（通信・書き込みなし。値は出さない）。"""
    ok = True
    problem = missing_supabase_message()
    if problem:
        ok = False
        print(f"NG Supabase: {problem}")
    else:
        print("OK Supabase: 設定あり（つながるかは実行時に分かる）")
    for name in (ESTATE_TOKEN, ADMIN_TOKEN):
        problem = _token_problem(name)
        if problem:
            ok = False
            print(f"NG token: {name} {problem}")
        else:
            print(f"OK token: {name}（有効かどうかは実行時に分かる）")

    def any_env(*names: str) -> bool:
        return any((os.environ.get(n) or "").strip() for n in names)

    if any_env("PERSONAL_NAME", "COMPANY_NAME", "REPRESENTATIVE_NAME"):
        print("OK 署名: 設定あり")
    else:
        print("-- 署名: 無い（文面の署名が空になる。PERSONAL_NAME で入れる）")
    if any_env("INQUIRY_GROK_HANDOFF_TO", "PERSONAL_EMAIL"):
        print("OK 調査を頼む先: 設定あり")
    else:
        print("-- 調査を頼む先: 無い（既定の宛先になる。ほかの人が使う時は INQUIRY_GROK_HANDOFF_TO を必ず入れる）")
    return 0 if ok else 1


def default_from_account() -> str:
    return str(load_template().get("from_account") or "estate")


def account_email(account: str) -> str:
    from jarvis_personal_config import personal_value

    key = ACCOUNT_EMAIL_KEYS.get(account)
    return personal_value(key).strip() if key else ""


def estate_email() -> str:
    return account_email("estate")


def account_for_deal_with_sb(sb: Any, deal: dict[str, Any]) -> str:
    for m in list_messages(sb, deal):
        payload = m.get("payload") or {}
        if payload.get("account") == "mail_admin":
            return "admin"
        if payload.get("account") == "mail_estate":
            return "estate"
    sj = sj_of(deal)
    if sj.get("account") == "mail_admin":
        return "admin"
    return default_from_account()


def is_self_email(from_email: str) -> bool:
    from jarvis_kurashift_re_inquiry_channel import is_self_email as _is_self

    return _is_self(from_email)


def header_map(headers: list[dict] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in headers or []:
        out[(h.get("name") or "").lower()] = h.get("value") or ""
    return out


def decode_body(payload: dict) -> str:
    parts = [payload]
    texts: list[str] = []
    while parts:
        p = parts.pop()
        body = p.get("body") or {}
        data = body.get("data")
        mime = (p.get("mimeType") or "").lower()
        if data and ("text/plain" in mime or not p.get("parts")):
            try:
                texts.append(base64.urlsafe_b64decode(data).decode("utf-8", "replace"))
            except Exception:
                pass
        for ch in p.get("parts") or []:
            parts.append(ch)
    return "\n".join(texts)[:12000]


def get_deal(sb: Any, deal_id: str) -> dict[str, Any]:
    resp = (
        sb.table("kurashift_re_deals")
        .select("*")
        .eq("id", deal_id)
        .limit(1)
        .execute()
    )
    rows = resp.data or []
    if not rows:
        raise SystemExit(f"deal not found: {deal_id}")
    return rows[0]


def sj_of(deal: dict[str, Any]) -> dict[str, Any]:
    sj = deal.get("summary_json")
    return dict(sj) if isinstance(sj, dict) else {}


def inquiry_fields(deal: dict[str, Any]) -> dict[str, Any]:
    """列があれば列、なければ summary_json（DDL 未適用時の箱）。"""
    sj = sj_of(deal)
    status = deal.get("inquiry_status") or sj.get("inquiry_status") or "none"
    thread = deal.get("inquiry_thread_id") or sj.get("inquiry_thread_id")
    sent = deal.get("inquiry_sent_at") or sj.get("inquiry_sent_at")
    return {"inquiry_status": status, "inquiry_thread_id": thread, "inquiry_sent_at": sent}


def update_inquiry(sb: Any, deal: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """列更新を試し、失敗したら summary_json に書く。"""
    deal_id = deal["id"]
    sj = sj_of(deal)
    for k, v in fields.items():
        if k.startswith("inquiry_") or k in ("summary_json",):
            continue
    patch_cols = {k: v for k, v in fields.items() if k != "summary_json"}
    for k, v in list(patch_cols.items()):
        if k.startswith("inquiry_"):
            sj[k] = v
    sj_patch = fields.get("summary_json")
    if isinstance(sj_patch, dict):
        sj.update(sj_patch)
    payload = {"updated_at": now_iso(), "summary_json": sj, **patch_cols}
    try:
        sb.table("kurashift_re_deals").update(payload).eq("id", deal_id).execute()
        return payload
    except Exception:
        # 列が無い環境
        soft = {"updated_at": now_iso(), "summary_json": sj}
        sb.table("kurashift_re_deals").update(soft).eq("id", deal_id).execute()
        return soft


def messages_table_ok(sb: Any) -> bool:
    try:
        sb.table("kurashift_re_deal_messages").select("id").limit(1).execute()
        return True
    except Exception:
        return False


def insert_message(sb: Any, deal: dict[str, Any], row: dict[str, Any]) -> str:
    """DB 表があれば insert。無ければ summary_json.messages に追記。

    kind が check 制約外（旧 DB）でも、送信後ステータス更新を止めない。
    """
    if messages_table_ok(sb):
        try:
            ins = sb.table("kurashift_re_deal_messages").insert(row).execute()
            return (ins.data or [{}])[0].get("id") or "ok"
        except Exception as e:
            err = str(e).lower()
            # unique gmail_id
            if "duplicate" in err or "23505" in err:
                return "dup"
            # kind_check 等: grok_handoff → first_inquiry にフォールバック
            if "23514" in err or "kind_check" in err:
                soft = dict(row)
                if soft.get("kind") == "grok_handoff":
                    soft["kind"] = "first_inquiry"
                    payload = soft.get("payload")
                    if isinstance(payload, dict):
                        soft["payload"] = {**payload, "handoff": True, "kind_fallback": True}
                    try:
                        ins = sb.table("kurashift_re_deal_messages").insert(soft).execute()
                        print("📎 inquiry_message: kind fallback to first_inquiry")
                        return (ins.data or [{}])[0].get("id") or "ok"
                    except Exception as e2:
                        print(f"📎 inquiry_message: insert skipped after fallback: {e2}")
                        return "skipped"
                print(f"📎 inquiry_message: insert skipped (constraint): {e}")
                return "skipped"
            raise
    sj = sj_of(deal)
    msgs = list(sj.get("messages") or [])
    gid = row.get("gmail_id")
    if gid and any(m.get("gmail_id") == gid for m in msgs):
        return "dup"
    msgs.append({**row, "id": row.get("gmail_id") or f"local-{len(msgs)+1}"})
    update_inquiry(sb, deal, summary_json={"messages": msgs})
    return "json"


def list_messages(sb: Any, deal: dict[str, Any]) -> list[dict[str, Any]]:
    if messages_table_ok(sb):
        resp = (
            sb.table("kurashift_re_deal_messages")
            .select("*")
            .eq("deal_id", deal["id"])
            .order("occurred_at")
            .execute()
        )
        return list(resp.data or [])
    return list(sj_of(deal).get("messages") or [])


def sibling_block(sb: Any, deal: dict[str, Any], to_email: str) -> dict[str, str] | None:
    """同じ物件の別案件に見送り・送信済みがあれば止める理由。読めない時は止める（送らない側に倒す）。"""
    from jarvis_kurashift_re_deal_dedupe_merge import fetch_all_deals
    from jarvis_kurashift_re_sibling_deals import outbound_hosts_by_deal, sibling_send_block

    try:
        deals = fetch_all_deals(sb)
        messages = []
        if messages_table_ok(sb):
            messages = list(
                sb.table("kurashift_re_deal_messages")
                .select("deal_id, direction, to_email, thread_id")
                .execute()
                .data
                or []
            )
    except Exception as e:
        return {"reason": f"sibling_check_failed:{type(e).__name__}", "sibling_id": ""}
    return sibling_send_block(deal, to_email, deals, outbound=outbound_hosts_by_deal(messages))


BAIRITSU_MARKER = "【倍率地域のため】"


def is_land_method_bairitsu(land_method: str | None) -> bool:
    return bool(land_method and "倍率" in str(land_method))


def grok_land_method(deal: dict[str, Any]) -> str:
    grok = sj_of(deal).get("grok") or {}
    if isinstance(grok, dict):
        return str(grok.get("land_method") or "").strip()
    return ""


def append_bairitsu_block(body: str, tmpl: dict[str, Any]) -> str:
    extra = str(tmpl.get("body_append_bairitsu") or "").strip()
    if not extra or BAIRITSU_MARKER in body:
        return body
    lines = body.splitlines()
    sig_idx = len(lines)
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i].strip()
        if line and not line.startswith("・") and "お世話" not in line and "併せて" not in line:
            if i >= len(lines) - 3:
                sig_idx = i
                break
    head = "\n".join(lines[:sig_idx]).rstrip()
    tail = "\n".join(lines[sig_idx:]).strip()
    merged = f"{head}\n\n{extra}"
    if tail:
        merged = f"{merged}\n\n{tail}"
    return merged.strip()


def build_preview(deal: dict[str, Any], *, to_email: str | None = None) -> dict[str, Any]:
    from jarvis_kurashift_re_inquiry_channel import (
        build_grok_handoff_body,
        build_grok_handoff_subject,
        classify_inquiry_channel,
    )

    tmpl = load_template()
    title = str(deal.get("title") or "物件")
    max_len = int(tmpl.get("title_short_max") or 40)
    title_short = title if len(title) <= max_len else title[: max_len - 1] + "…"
    agent_subject = str(tmpl.get("subject_template") or "物件資料のご依頼（{title_short}）").format(
        title_short=title_short
    )
    company = (os.environ.get("COMPANY_NAME") or "").strip()
    rep = (os.environ.get("REPRESENTATIVE_NAME") or "").strip()
    personal = (os.environ.get("PERSONAL_NAME") or "").strip()
    from_acct = str(tmpl.get("from_account") or "estate")
    if from_acct == "estate" and personal:
        sig_t = personal
    else:
        sig_t = str(tmpl.get("signature_template") or "").format(
            company_name=company, representative_name=rep
        ).strip()
    agent_body = str(tmpl.get("body_template") or "").format(signature=sig_t).strip()
    land_method = grok_land_method(deal)
    bairitsu = is_land_method_bairitsu(land_method)
    if bairitsu:
        agent_body = append_bairitsu_block(agent_body, tmpl)

    classified = classify_inquiry_channel(deal, explicit_to=to_email)
    channel = classified["channel"]

    if channel == "not_applicable":
        return {
            "deal_id": deal["id"],
            "to": "",
            "subject": agent_subject,
            "body": agent_body,
            "from_account": tmpl.get("from_account") or "estate",
            "ops_notion_url": tmpl.get("ops_notion_url") or "",
            "land_method": land_method or None,
            "land_method_bairitsu": bairitsu,
            "inquiry_channel": channel,
            "channel_reason": classified["reason"],
        }

    if channel == "agent_email":
        return {
            "deal_id": deal["id"],
            "to": classified["to"],
            "subject": agent_subject,
            "body": agent_body,
            "from_account": tmpl.get("from_account") or "estate",
            "ops_notion_url": tmpl.get("ops_notion_url") or "",
            "land_method": land_method or None,
            "land_method_bairitsu": bairitsu,
            "inquiry_channel": channel,
            "channel_reason": classified["reason"],
        }

    # listing_web / grok_handoff: 仲介メールが無いので handoff 先へ依頼メール
    # （classified["to"] が掲載URLのままだと Gmail 送信が落ちる）
    from jarvis_kurashift_re_inquiry_channel import handoff_to

    handoff_addr = handoff_to()
    return {
        "deal_id": deal["id"],
        "to": handoff_addr,
        "subject": build_grok_handoff_subject(title, max_len),
        "body": build_grok_handoff_body(
            deal, inquiry_subject=agent_subject, inquiry_body=agent_body
        ),
        "from_account": tmpl.get("from_account") or "estate",
        "ops_notion_url": tmpl.get("ops_notion_url") or "",
        "land_method": land_method or None,
        "land_method_bairitsu": bairitsu,
        "inquiry_channel": "grok_handoff",
        "channel_reason": classified["reason"],
        "listing_url": classified["to"] if channel == "listing_web" else "",
    }


def send_inquiry(
    sb: Any,
    deal_id: str,
    *,
    to_email: str,
    subject: str | None,
    body: str | None,
    confirm: bool,
    dry_run: bool,
    handoff: bool | None = None,
    inquiry_channel: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    from jarvis_kurashift_re_inquiry_channel import (
        is_kamiooya_ops_email,
        is_self_email as channel_is_self,
    )

    from_acct = default_from_account()
    print(f"使用アカウント: {from_acct} / Gmail API（第一問い合わせ送信）")
    deal = get_deal(sb, deal_id)
    prev = build_preview(deal, to_email=to_email)
    channel = (inquiry_channel or prev.get("inquiry_channel") or "").strip()
    if handoff is None:
        handoff = channel == "grok_handoff"
    if channel == "not_applicable" or prev.get("inquiry_channel") == "not_applicable":
        out = {"ok": False, "error": "not_applicable", "deal_id": deal_id}
        print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return out

    to_email = (to_email or prev["to"] or "").strip()
    subject = (subject or prev["subject"]).strip()
    body = (body or prev["body"]).strip()
    if not handoff and is_land_method_bairitsu(grok_land_method(deal)):
        body = append_bairitsu_block(body, load_template())
    # listing_web 等で To が URL のまま来たら handoff 先へ差し替え
    if to_email and "@" not in to_email and (
        handoff or (prev.get("inquiry_channel") == "grok_handoff")
    ):
        from jarvis_kurashift_re_inquiry_channel import handoff_to as _handoff_to

        to_email = _handoff_to()
        handoff = True
    if not to_email or "@" not in to_email:
        out = {"ok": False, "error": "to email required", "deal_id": deal_id, "to": to_email}
        print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return out
    if not handoff and channel_is_self(to_email):
        out = {
            "ok": False,
            "error": "agent_to_is_self",
            "deal_id": deal_id,
        }
        print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return out
    # 神大家運営・事務局へ第一問合せテンプレを送らない（2026-09-20 誤送信）
    if not handoff and is_kamiooya_ops_email(to_email):
        out = {
            "ok": False,
            "error": "agent_to_is_kamiooya_ops",
            "deal_id": deal_id,
            "to": to_email,
        }
        print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return out
    if not confirm and not dry_run:
        return {"ok": False, "error": "need --i-confirm-send or --dry-run"}

    # 全停止（config inquiry_send_stop / env JARVIS_INQUIRY_SEND_STOP）。送信の最終関門。
    if not dry_run:
        from jarvis_kurashift_re_inquiry_rules import inquiry_send_stop_reason

        stop = inquiry_send_stop_reason()
        if stop:
            out = {"ok": False, "error": "send_stopped", "reason": stop, "deal_id": deal_id}
            print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
            return out

    # 311 送信前品質（誤送防止）。二重送信ロックではない。
    if confirm and not dry_run and not handoff:
        gate = _run_inquiry_311_gate(
            to_email=to_email, subject=subject, body=body
        )
        if not gate.get("ok"):
            out = {
                "ok": False,
                "error": f"gate_311_ng:{gate.get('reason') or 'NG'}",
                "deal_id": deal_id,
                "to": to_email,
                "gate_311": gate,
            }
            print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
            return out

    # at-most-once: 同種のみスキップ（grok_handoff 済でも仲介への first_inquiry は送る）
    target_kind = "grok_handoff" if handoff else "first_inquiry"
    existing = list_messages(sb, deal)
    for m in existing:
        if (
            m.get("kind") == target_kind
            and m.get("direction") == "outbound"
            and m.get("gmail_id")
        ):
            out = {
                "ok": True,
                "skipped": "already_sent",
                "deal_id": deal_id,
                "gmail_id": m.get("gmail_id"),
                "thread_id": m.get("thread_id"),
            }
            print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
            return out

    fields = inquiry_fields(deal)
    cur_status = fields.get("inquiry_status")
    # awaiting_first_inquiry = S1 handoff 後の送信待ち（送信してよい）
    # awaiting_grok = 自分宛 Grok 依頼済（再送しない。force 時のみ）
    # 「sending」はキュー投入側（KURASHIFT 画面・Slack ゲート）も送信前に付ける。
    # 本当に送信途中だったか（このスクリプトが Gmail 送信直前に印を付けたか）で判定する。
    # 印なしの sending をスキップすると、送信予約だけ入って一度も送られない（2026-10 に25件発生）。
    send_started = sj_of(deal).get("inquiry_send_started_at")
    if not force:
        if cur_status in ("awaiting_reply", "has_reply") or (
            cur_status == "sending" and send_started
        ):
            out = {"ok": True, "skipped": "inquiry_already_active", "deal_id": deal_id}
            print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
            return out
        if handoff and cur_status == "awaiting_grok":
            out = {"ok": True, "skipped": "inquiry_already_active", "deal_id": deal_id}
            print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
            return out
        # 同じ物件の別案件（業者の返信から出来た重複など）が見送り・送信済みなら送らない（2026-12-28）。
        # 判定は案件をまたぐ。--force の時だけ通す
        if not handoff:
            block = sibling_block(sb, deal, to_email)
            if block:
                out = {"ok": False, "error": block["reason"], "deal_id": deal_id,
                       "sibling_id": block["sibling_id"]}
                print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
                return out

    result = {
        "ok": True,
        "deal_id": deal_id,
        "to": to_email,
        "subject": subject,
        "dry_run": dry_run,
        "inquiry_channel": "grok_handoff" if handoff else "agent_email",
        "handoff": bool(handoff),
    }
    if dry_run:
        result["body_preview"] = body[:400]
        print(f"KURASHIFT_RESULT:{json.dumps(result, ensure_ascii=False)}")
        return result

    # 先に sending と送信開始の印を書いてから送る（クラッシュ時の二重送信を抑止）
    update_inquiry(
        sb,
        deal,
        inquiry_status="sending",
        summary_json={"inquiry_send_started_at": now_iso()},
    )
    deal = get_deal(sb, deal_id)

    try:
        svc = gmail_for_account(from_acct)
        sender = svc.users().getProfile(userId="me").execute().get("emailAddress", "").strip()
        if not sender:
            raise RuntimeError("sender_profile_empty: 差出人を確認できないため送信しません")
        msg = MIMEText(body, _charset="utf-8")
        msg["to"] = to_email
        msg["subject"] = subject
        apply_archive_bcc(msg, sender) if from_acct == "estate" else False
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
        sent = (
            svc.users()
            .messages()
            .send(userId="me", body={"raw": raw})
            .execute()
        )
    except Exception as e:
        update_inquiry(
            sb,
            deal,
            inquiry_status="draft",
            summary_json={"inquiry_send_started_at": None},
        )
        out = {"ok": False, "error": f"send_failed:{type(e).__name__}:{e}", "deal_id": deal_id}
        print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
        return out

    gmail_id = sent.get("id")
    thread_id = sent.get("threadId")
    from_email = account_email(from_acct) or estate_email()
    payload_account = ACCOUNT_PAYLOAD.get(from_acct, "mail_estate")
    kind = "grok_handoff" if handoff else "first_inquiry"
    insert_message(
        sb,
        deal,
        {
            "deal_id": deal_id,
            "direction": "outbound",
            "kind": kind,
            "gmail_id": gmail_id,
            "thread_id": thread_id,
            "from_email": from_email,
            "to_email": to_email,
            "subject": subject,
            "body_text": body,
            "occurred_at": now_iso(),
            "payload": {"account": payload_account, "handoff": bool(handoff)},
        },
    )
    next_status = "awaiting_grok" if handoff else "awaiting_reply"
    fp_patch: dict[str, Any] = {
        "inquiry_channel": "grok_handoff" if handoff else "agent_email"
    }
    try:
        # 送信時に fingerprint を正本化（ガード・マージ用）
        from jarvis_kurashift_re_deal_dedupe_merge import deal_fingerprint

        fp = deal_fingerprint(deal)
        if fp and not str(fp).startswith("id:"):
            fp_patch["property_fingerprint"] = fp
            try:
                sb.table("kurashift_re_deals").update(
                    {
                        "property_fingerprint": fp,
                        "updated_at": now_iso(),
                    }
                ).eq("id", deal_id).execute()
            except Exception:
                pass
    except Exception:
        pass
    update_inquiry(
        sb,
        deal,
        inquiry_status=next_status,
        inquiry_thread_id=thread_id,
        inquiry_sent_at=now_iso(),
        summary_json=fp_patch,
    )
    try:  # 段階（依頼デッキ）。失敗しても送信後の処理を止めない
        from jarvis_deal_stage import safe_set_stage

        safe_set_stage(
            deal_id,
            "researching" if handoff else "inquiry",
            actor="jarvis_kurashift_re_inquiry",
            only_if_null_or_before=True,
        )
    except Exception as e:  # noqa: BLE001
        print(f"# deal_stage import/書き込み失敗: {type(e).__name__}")
    if not handoff and deal.get("status") == "info":
        try:
            sb.table("kurashift_re_deals").update(
                {"status": "viewing", "updated_at": now_iso()}
            ).eq("id", deal_id).execute()
        except Exception:
            pass
    try:
        from jarvis_kurashift_deal_events import insert_deal_event

        insert_deal_event(
            sb,
            deal_id=deal_id,
            event_type="inquiry_sent" if not handoff else "grok_handoff_sent",
            summary=(
                f"Grok問合せ依頼: {to_email}"
                if handoff
                else f"第一問合せ送信: {to_email}"
            ),
            actor="jarvis",
            payload={"thread_id": thread_id, "gmail_id": gmail_id, "handoff": bool(handoff)},
        )
    except Exception:
        pass
    result.update(
        {
            "gmail_id": gmail_id,
            "thread_id": thread_id,
            "inquiry_status": next_status,
        }
    )
    print(f"📎 inquiry_send: to={to_email} thread={thread_id} status={next_status}")
    print(f"KURASHIFT_RESULT:{json.dumps(result, ensure_ascii=False)}")
    return result


POLL_STATUSES = ("awaiting_reply", "has_reply", "sending", "sent")
POLL_PAGE = 500


def poll_target_deals(sb: Any, deal_id: str | None = None) -> list[dict[str, Any]]:
    """返信を見に行く案件。deal_id 指定時はその1件、無ければ返事待ち・返事ありを全部。

    2026-12-29 までは順番も条件も無い 200 行だけを読んでいて、返事待ちの大半を見ていなかった。
    update_inquiry は列に書けない時 summary_json だけに書くので、そちらの状態でも拾う。
    """
    if deal_id:
        return list(sb.table("kurashift_re_deals").select("*").eq("id", deal_id).limit(1).execute().data or [])
    out: list[dict[str, Any]] = []
    start = 0
    statuses = ",".join(POLL_STATUSES)
    while True:
        rows = (
            sb.table("kurashift_re_deals")
            .select("*")
            .or_(f"inquiry_status.in.({statuses}),summary_json->>inquiry_status.in.({statuses})")
            .neq("status", "archived")
            .order("id")
            .range(start, start + POLL_PAGE - 1)
            .execute()
            .data
            or []
        )
        out.extend(rows)
        if len(rows) < POLL_PAGE:
            return out
        start += POLL_PAGE


def _is_not_found(e: Exception) -> bool:
    return str(getattr(getattr(e, "resp", None), "status", "")) == "404"


def poll_replies(sb: Any, *, deal_id: str | None = None, dry_run: bool = False) -> dict[str, Any]:
    print("使用アカウント: estate（主）+ admin（既存スレッド） / Gmail API（返信取込）")
    deals = poll_target_deals(sb, deal_id)
    svc_cache: dict[str, Any] = {}
    appended = 0
    scanned = 0
    no_thread = 0
    failed = 0

    def service(acct: str) -> Any:
        if acct not in svc_cache:
            try:
                svc_cache[acct] = gmail_for_account(acct)
            except Exception as e:
                print(f"# gmail {acct}: {type(e).__name__}: {e}")
                svc_cache[acct] = None
        return svc_cache[acct]

    def read_thread(acct: str, thread_id: str) -> dict[str, Any]:
        return service(acct).users().threads().get(userId="me", id=thread_id, format="full").execute()

    for deal in deals:
        fields = inquiry_fields(deal)
        if fields.get("inquiry_status") == "awaiting_grok":
            continue
        acct = account_for_deal_with_sb(sb, deal)
        thread_id = fields.get("inquiry_thread_id")
        if not thread_id:
            # summary_json メッセージから推定
            msgs = list_messages(sb, deal)
            for m in msgs:
                if m.get("direction") == "outbound" and m.get("thread_id"):
                    thread_id = m["thread_id"]
                    break
        if not thread_id:
            no_thread += 1
            continue
        if service(acct) is None:
            failed += 1
            continue
        scanned += 1
        try:
            full = read_thread(acct, thread_id)
        except Exception as e:
            # 送った箱の記録が違うことがある。無い時だけ、もう片方の箱を見る
            other = "admin" if acct == "estate" else "estate"
            err: Exception | None = e
            if _is_not_found(e) and service(other) is not None:
                try:
                    full = read_thread(other, thread_id)
                    acct, err = other, None
                except Exception as e2:
                    err = e2
            if err is not None:
                failed += 1
                print(f"# thread {thread_id}: {type(err).__name__} (deal={str(deal['id'])[:8]})")
                continue
        svc = service(acct)
        payload_account = ACCOUNT_PAYLOAD.get(acct, "mail_estate")
        existing = {m.get("gmail_id") for m in list_messages(sb, deal) if m.get("gmail_id")}
        for m in full.get("messages") or []:
            mid = m.get("id")
            if not mid:
                continue
            if not dry_run and "UNREAD" in (m.get("labelIds") or []):
                try:
                    svc.users().messages().modify(
                        userId="me",
                        id=str(mid),
                        body={"removeLabelIds": ["UNREAD"]},
                    ).execute()
                except Exception:
                    pass
            if mid in existing:
                continue
            payload = m.get("payload") or {}
            hm = header_map(payload.get("headers"))
            from_raw = hm.get("from", "")
            _, from_email = parseaddr(from_raw)
            from_email = (from_email or "").lower()
            is_self = is_self_email(from_email)
            direction = "outbound" if is_self else "inbound"
            kind = "first_inquiry" if is_self else "reply"
            date_hdr = hm.get("date", "")
            try:
                occurred = parsedate_to_datetime(date_hdr) if date_hdr else datetime.now(timezone.utc)
                if occurred.tzinfo is None:
                    occurred = occurred.replace(tzinfo=timezone.utc)
            except Exception:
                occurred = datetime.now(timezone.utc)
            row = {
                "deal_id": deal["id"],
                "direction": direction,
                "kind": kind,
                "gmail_id": mid,
                "thread_id": thread_id,
                "from_email": from_email,
                "to_email": parseaddr(hm.get("to", ""))[1],
                "subject": hm.get("subject") or "",
                "body_text": decode_body(payload),
                "occurred_at": occurred.isoformat(),
                "payload": {"account": payload_account},
            }
            if dry_run:
                print(f"  dry-run would add {direction} {mid} {row['subject'][:60]}")
                continue
            r = insert_message(sb, deal, row)
            if r != "dup":
                appended += 1
                if direction == "inbound":
                    # 読む件数が増えて1周が長くなった。始めに読んだ古い summary_json で上書きしないよう読み直す
                    deal = get_deal(sb, deal["id"])
                    update_inquiry(sb, deal, inquiry_status="has_reply")
                    try:  # 段階（依頼デッキ）。失敗しても取込を止めない
                        from jarvis_deal_stage import safe_set_stage

                        safe_set_stage(
                            deal["id"],
                            "replied",
                            actor="jarvis_kurashift_re_inquiry",
                            only_if_null_or_before=True,
                        )
                    except Exception as e:  # noqa: BLE001
                        print(f"# deal_stage import/書き込み失敗: {type(e).__name__}")
                    try:
                        from jarvis_kurashift_deal_events import insert_deal_event

                        insert_deal_event(
                            sb,
                            deal_id=str(deal["id"]),
                            event_type="inquiry_reply",
                            summary=f"返信: {(row.get('subject') or '')[:80]}",
                            actor="jarvis",
                            payload={"gmail_id": mid, "from": from_email},
                        )
                    except Exception:
                        pass
                    deal = get_deal(sb, deal["id"])  # refresh sj
                    if not dry_run:
                        try:
                            import importlib.util

                            _pdf_path = (
                                Path(__file__).resolve().parent
                                / "jarvis_kurashift_re_deal_pdf_fetch.py"
                            )
                            _spec = importlib.util.spec_from_file_location(
                                "kurashift_pdf_fetch", _pdf_path
                            )
                            if _spec and _spec.loader:
                                _mod = importlib.util.module_from_spec(_spec)
                                _spec.loader.exec_module(_mod)
                                pr = _mod.fetch_pdfs_for_deal(sb, deal, dry_run=False, account=acct)
                                if int(pr.get("saved") or 0) > 0:
                                    print(
                                        f"# pdf_fetch deal={deal['id'][:8]}… "
                                        f"saved={pr.get('saved')}"
                                    )
                        except Exception as e:
                            print(f"# pdf_fetch soft-fail: {type(e).__name__}: {e}")
                        try:
                            from jarvis_kurashift_re_reply_extract import (
                                extract_deal,
                                load_fields_cfg,
                                emit_grok_mail_draft,
                            )

                            er = extract_deal(
                                sb, deal, load_fields_cfg(), dry_run=False
                            )
                            emit_grok_mail_draft(deal, er)
                            print(
                                f"# reply_extract deal={str(deal['id'])[:8]}… "
                                f"{er.get('stats')}"
                            )
                        except Exception as e:
                            print(f"# reply_extract soft-fail: {type(e).__name__}: {e}")
    out = {
        "ok": True,
        "targets": len(deals),
        "scanned_threads": scanned,
        "no_thread": no_thread,
        "failed_threads": failed,
        "appended": appended,
        "dry_run": dry_run,
    }
    print(
        f"📎 inquiry_poll: targets={len(deals)} scanned={scanned} no_thread={no_thread} "
        f"failed={failed} appended={appended}"
    )
    print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
    return out


def build_ops_pack(sb: Any, deal_id: str) -> dict[str, Any]:
    deal = get_deal(sb, deal_id)
    tmpl = load_template()
    msgs = list_messages(sb, deal)
    lines = [
        f"【千三つ・運営相談パック】{deal.get('title')}",
        f"deal_id: {deal_id}",
        f"status: {deal.get('status')} / inquiry: {inquiry_fields(deal).get('inquiry_status')}",
        f"area: {deal.get('area') or '—'} / structure: {deal.get('structure') or '—'}",
        f"price_man: {deal.get('price_man')} / yield: {deal.get('yield_pct')}",
        f"source: {deal.get('source')}",
        "",
    ]
    grok = sj_of(deal).get("grok")
    if isinstance(grok, dict) and grok:
        lines.extend(
            [
                "【Grok 調査要約】",
                f"  駐車場: {grok.get('parking') or '—'}",
                f"  倍率/方式: {grok.get('land_ratio') or '—'} ({grok.get('land_method') or '—'})",
                f"  土地値100%: {grok.get('land100') or '—'} ({grok.get('land100_ratio') or '—'})",
                f"  路線価: {grok.get('route_price_tsubo') or '—'} / 積算: {grok.get('land_appraisal_man') or '—'}万",
                f"  人口: {grok.get('population_eval') or '—'}",
                f"  ハザード: {grok.get('hazard_eval') or '—'} "
                f"(洪水:{grok.get('hazard_flood') or '—'} 土砂:{grok.get('hazard_landslide') or '—'})",
                f"  聞く価値: {grok.get('listen_value') or '—'} — {grok.get('reason_line') or ''}",
                "",
            ]
        )
    lines.extend(
        [
        "【Notion 購入判断メモ】",
        str(tmpl.get("ops_notion_url") or ""),
        "",
        "【メール経緯】",
        ]
    )
    for m in msgs:
        lines.append(
            f"— {m.get('occurred_at','')} [{m.get('direction')}/{m.get('kind')}] "
            f"{m.get('from_email')} → {m.get('to_email')}"
        )
        lines.append(f"件名: {m.get('subject')}")
        lines.append((m.get("body_text") or "")[:3000])
        lines.append("")
    body = "\n".join(lines)
    try:
        import importlib.util

        _fd_path = Path(__file__).resolve().parent / "jarvis_kurashift_re_ops_form_draft.py"
        _spec = importlib.util.spec_from_file_location("kurashift_form_draft", _fd_path)
        if _spec and _spec.loader:
            _mod = importlib.util.module_from_spec(_spec)
            _spec.loader.exec_module(_mod)
            ac = _mod.count_attachments(deal_id, sb)
            fd = _mod.build_form_draft(deal, attach_count=ac)
            body = body + "\n\n" + str(fd.get("markdown") or "")
            sj = sj_of(deal)
            sj["ops_form_draft"] = {
                "at": fd.get("generated_at"),
                "form_url": fd.get("form_url"),
                "missing_count": fd.get("missing_count"),
                "markdown": fd.get("markdown"),
            }
            sb.table("kurashift_re_deals").update(
                {"summary_json": sj, "updated_at": now_iso()}
            ).eq("id", deal_id).execute()
    except Exception as e:
        print(f"# ops_form_draft soft-fail: {type(e).__name__}: {e}")
    title = f"運営相談: {(deal.get('title') or '')[:80]}"
    meta = {
        "deal_id": deal_id,
        "notion_url": tmpl.get("ops_notion_url"),
        "source": "re_deal_ops_pack",
    }
    # lane=realestate（制約未更新なら general）
    try:
        ins = (
            sb.table("kurashift_consultations")
            .insert(
                {
                    "title": title,
                    "body": body,
                    "lane": "realestate",
                    "status": "open",
                    "metadata": meta,
                    "updated_at": now_iso(),
                }
            )
            .execute()
        )
    except Exception:
        ins = (
            sb.table("kurashift_consultations")
            .insert(
                {
                    "title": title,
                    "body": body,
                    "lane": "general",
                    "status": "open",
                    "metadata": {**meta, "lane_fallback": "general"},
                    "updated_at": now_iso(),
                }
            )
            .execute()
        )
    cid = (ins.data or [{}])[0].get("id")
    out = {"ok": True, "consultation_id": cid, "deal_id": deal_id, "message_count": len(msgs)}
    print(f"📎 ops_pack: consultation={cid} messages={len(msgs)}")
    print(f"KURASHIFT_RESULT:{json.dumps(out, ensure_ascii=False)}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="第一問い合わせ・返信取込・運営相談パック（詳しい使い方はファイル先頭の説明）")
    ap.add_argument("--check", action="store_true", help="設定と token の確認だけ（通信・書き込みなし）")
    ap.add_argument("--preview-deal-id", default="", help="この案件の文面を出すだけ")
    ap.add_argument("--send-deal-id", default="", help="この案件の第一問い合わせを送る（--i-confirm-send か --dry-run が要る）")
    ap.add_argument("--to", default="", help="宛先（省略時は案件から決める）")
    ap.add_argument("--subject", default="", help="件名（省略時はひな形）")
    ap.add_argument("--body", default="", help="本文（省略時はひな形）")
    ap.add_argument("--i-confirm-send", action="store_true", help="人の確認が済んだ印。付けると本当に送る")
    ap.add_argument("--handoff", action="store_true", help="Grok 依頼メール（awaiting_grok）")
    ap.add_argument(
        "--inquiry-channel",
        default="",
        help="agent_email | grok_handoff（省略時は自動判定）",
    )
    ap.add_argument("--poll-replies", action="store_true", help="返信を案件へ取り込み、既読にする")
    ap.add_argument("--deal-id", default="", help="poll/pack の対象絞り込み")
    ap.add_argument("--build-ops-pack", action="store_true", help="運営相談を1件作る（--dry-run は効かない）")
    ap.add_argument("--dry-run", action="store_true", help="送信・返信取込を読むだけにする")
    ap.add_argument("--force", action="store_true", help="強制送信（awaiting_grok からの送信等）")
    args = ap.parse_args()
    if args.check:
        return check()
    sb = sb_client()

    if args.preview_deal_id:
        deal = get_deal(sb, args.preview_deal_id)
        prev = build_preview(deal, to_email=args.to or None)
        print(json.dumps(prev, ensure_ascii=False, indent=2))
        print(f"KURASHIFT_RESULT:{json.dumps({'ok': True, **prev}, ensure_ascii=False)}")
        return 0
    if args.send_deal_id:
        handoff_flag: bool | None = True if args.handoff else None
        if args.inquiry_channel == "grok_handoff":
            handoff_flag = True
        elif args.inquiry_channel == "agent_email":
            handoff_flag = False
        r = send_inquiry(
            sb,
            args.send_deal_id,
            to_email=args.to,
            subject=args.subject or None,
            body=args.body or None,
            confirm=args.i_confirm_send,
            dry_run=args.dry_run,
            handoff=handoff_flag,
            inquiry_channel=args.inquiry_channel or None,
            force=args.force,
        )
        if not args.i_confirm_send and not args.dry_run and not r.get("ok"):
            print(f"送っていません: {r.get('error')}", file=sys.stderr)
        return 0 if r.get("ok") else 1
    if args.poll_replies:
        if not any((token_dir() / name).is_file() for name in (ESTATE_TOKEN, ADMIN_TOKEN)):
            print(
                "Gmail の token がどちらも無いので止めました（何も書いていません）。--check で足りない物を確かめてください",
                file=sys.stderr,
            )
            return 2
        r = poll_replies(sb, deal_id=args.deal_id or None, dry_run=args.dry_run)
        return 0 if r.get("ok") else 1
    if args.build_ops_pack:
        if not args.deal_id:
            raise SystemExit("--deal-id required with --build-ops-pack")
        r = build_ops_pack(sb, args.deal_id)
        return 0 if r.get("ok") else 1
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
