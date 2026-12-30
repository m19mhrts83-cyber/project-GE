#!/usr/bin/env python3
"""
夜間トリアージ — パートナー以外（admin Gmail）の未返信候補・返信送信。

メール振り分け:

1. **パートナー**（`連絡先一覧.yaml`）
   → Jarvis「パートナー」レーン（管理・運用軸）。
   → 物件紹介シグナルがあっても partner レーンは維持。あわせて **KURASHIFT 評価にも載せうる**（二重経路・排他ではない）。
2. **不動産購入・物件紹介**（差出がパートナーでも可）
   → KURASHIFT（選定〜比較）。非パートナー分は Jarvis general には出さない。
3. **その他（非パートナー）**
   → Jarvis general。取込時に `kind=mail`（要確認）／`kind=skim`（要約用）へ振り分け。
   → **Gmail 既読は Dashboard／KURASHIFT 取込時点**（閉じたときではないのが本線）。
"""
from __future__ import annotations

from jarvis_mail_full_text import body_metadata, original_ready_for_slack

import base64
import hashlib
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from email.utils import parseaddr
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
MANUAL_DIR = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"

DEFAULT_CONTACT_YAML = (
    Path.home()
    / "Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部"
    / "C2_ルーティン作業/26_パートナー社への相談/000_共通/連絡先一覧.yaml"
)

NOISE_FROM_RE = re.compile(
    r"(noreply|no-reply|no_reply|donotreply|do-not-reply|mailer-daemon|"
    r"notifications?@|newsletter|news@|info@google|facebookmail|"
    r"linkedin\.com|appleid\.apple|github\.com|amazon\.|paypal\.|"
    r"stripe\.com|notion\.so|slack\.com|zoom\.us)",
    re.I,
)
NOISE_SUBJECT_RE = re.compile(
    r"(unsubscribe|配信停止|メルマガ|newsletter|ご注文|領収書の控え|"
    r"security alert|ログインの新しい|verify your|確認コード|"
    r"ワンタイム|OTP|password reset|パスワードリセット)",
    re.I,
)

# 購入・紹介シグナル（KURASHIFT 評価側でも使う。Jarvis general からは非パートナー分を除外）
RE_PURCHASE_MAIL_RE = re.compile(
    r"(物件紹介|収益物件|戸建(て|)|土地値|不動産投資|"
    r"投資用(不動産|物件)|利回り\s*[：:]?\s*\d|"
    r"物件情報|空き家再生|中古戸建|"
    r"買付|販売図面|健美家|楽待|レインズ|"
    r"表面利回り|想定利回り|満室経営|一棟(アパート|マンション|物件)?|"
    r"物件選定|指値|融資付(き|)|区分(投資|マンション)|"
    r"新着物件|フルローン|稼働中)",
    re.I,
)

# 要確認に上げるシグナル（返信・期限・依頼）
NEEDS_ACTION_RE = re.compile(
    r"(ご確認|ご返信|ご返答|ご回答|お願い|ご対応|至急|期限|"
    r"までに|お返事|お返事ください|要返信|ご連絡ください|"
    r"アンケート|署名|同意|承認|決裁|見積|請求|振込|"
    r"please\s+(reply|confirm|respond)|action\s+required|"
    r"response\s+needed|deadline)",
    re.I,
)

# 要約用（skim）寄り
SKIM_HINT_RE = re.compile(
    r"(ニュース|メルマガ|newsletter|週刊|日刊|ダイジェスト|"
    r"キャンペーン|セール|ポイント付与|お知らせのみ|"
    r"配信停止|unsubscribe|広告|プロモーション|"
    r"リリースノート|changelog|新機能のご案内)",
    re.I,
)


# --- 取込の上限・クエリ（2026-11-28 オーナー決定: 重要な自動通知が40件上限と no-reply 除外で落ちていた） ---
# 取得上限（threads.list の打ち切り）。環境変数 GENERAL_MAX_THREADS または引数で上書き可。
DEFAULT_MAX_THREADS = 200
# True: 母数を未読に絞る（既読は対応済みとみなす）。False か環境変数 GENERAL_UNREAD_ONLY=0 で従来クエリへ戻せる。
UNREAD_ONLY = True

# no-reply 系でも残す「本人の対応が要る自動通知」の件名語（迷ったら従来どおり捨てる側）
NOREPLY_ADDR_ONLY_RE = re.compile(
    r"(noreply|no-reply|no_reply|donotreply|do-not-reply)", re.I
)
NOREPLY_URGENT_SUBJECT_RE = re.compile(
    r"(未済|未払|未納|エラー|期限|提出|再認証|残高不足|引き落とし|引落|督促|"
    r"ご対応のお願い|ご対応願い|ご対応ください|連携が(切れ|解除|失敗)|"
    r"action\s+required|payment\s+(failed|overdue))",
    re.I,
)
# 配信停止語のある販促・広告・新規登録通知は強語があっても残さない（#662 の決まり）
NOREPLY_PROMO_RE = re.compile(
    r"(キャンペーン|お得|セール|クーポン|ポイント(付与|還元|アップ)|広告|プロモーション|"
    r"配信停止|unsubscribe|新規登録|sale|coupon)",
    re.I,
)


# 2026-12-12: 件名だけで見逃すと困る通知は skim に落とさず mail に上げる（販促語があれば除く）。
#   支払い未確認／期限つきの周知（〜までに）／情報漏えい・個人情報の流出
MUST_SEE_SUBJECT_RE = re.compile(
    r"(お?支払い(が|を)?(確認できません|確認できませんでした|未確認|が完了していません)|支払い未確認|"
    r"(決済|引き落とし|お引落し?)(が)?(できません|できませんでした|失敗)|"
    r"((\d{1,2}/\d{1,2}|\d{1,2}月\d{1,2}日)[^まで]{0,16}(\([^)]{1,3}\)|（[^）]{1,3}）)?[^まで]{0,12}までに)|"
    r"(情報|個人情報|お客さま情報|お客様情報|顧客情報)[^。]{0,20}(漏えい|漏洩|流出)|"
    r"(漏えい|漏洩|流出)(の)?(お知らせ|について|のおそれ|の恐れ|事案))",
)
MUST_SEE_PROMO_RE = re.compile(r"(キャンペーン|プレゼント|ギフト|クーポン|セール|割引|ポイント|無料|限定|特典|お得)")


_MUST_SEE_PAYMENT_RE = re.compile(r"(支払い|決済|引き落とし|お引落)")
_MUST_SEE_LEAK_RE = re.compile(r"(漏えい|漏洩|流出)")


def must_see_reason(subject: str) -> str | None:
    """見逃し防止で mail に上げる通知の種類: "payment" / "leak" / "deadline"。該当しなければ None。"""
    subj = subject or ""
    if MUST_SEE_PROMO_RE.search(subj) or not MUST_SEE_SUBJECT_RE.search(subj):
        return None
    if _MUST_SEE_PAYMENT_RE.search(subj):
        return "payment"
    if _MUST_SEE_LEAK_RE.search(subj):
        return "leak"
    return "deadline"


def is_must_see_notice(subject: str) -> bool:
    """支払い未確認・期限つき周知・情報漏えいの通知か（件名のみ・販促語があれば False）。"""
    return must_see_reason(subject) is not None


# 見逃し防止で上げた通知に付ける注意（支払い・漏えいの通知はフィッシングの典型。本物かは送信元で確かめる）
MUST_SEE_CAUTION = {
    "payment": "見逃し防止で要確認に上げた通知です。支払いの通知はフィッシングの可能性があります。リンクを開く前に送信元ドメインが本物のカード会社・銀行か確かめてください",
    "leak": "見逃し防止で要確認に上げた通知です。漏えいの通知はフィッシングの可能性があります。リンクを開く前に送信元ドメインが本物か確かめてください",
}


def resolve_max_threads(max_threads: int | None = None) -> int:
    if max_threads is not None and int(max_threads) > 0:
        return int(max_threads)
    try:
        v = int(os.environ.get("GENERAL_MAX_THREADS") or 0)
    except ValueError:
        v = 0
    return v if v > 0 else DEFAULT_MAX_THREADS


def resolve_unread_only(unread_only: bool | None = None) -> bool:
    if unread_only is not None:
        return bool(unread_only)
    env = (os.environ.get("GENERAL_UNREAD_ONLY") or "").strip().lower()
    if env in ("0", "false", "no", "off"):
        return False
    if env in ("1", "true", "yes", "on"):
        return True
    return UNREAD_ONLY


def build_general_query(lookback_days: int, unread_only: bool | None = None) -> str:
    q = f"in:inbox newer_than:{max(1, lookback_days)}d -category:promotions -category:social"
    if resolve_unread_only(unread_only):
        q += " is:unread"
    return q


def is_noreply_urgent_notice(from_email: str, subject: str) -> bool:
    """no-reply 系の自動通知のうち、件名に強い要対応語があり販促でないもの。"""
    if not NOREPLY_ADDR_ONLY_RE.search(from_email or ""):
        return False
    subj = subject or ""
    if NOREPLY_PROMO_RE.search(subj):
        return False
    return bool(NOREPLY_URGENT_SUBJECT_RE.search(subj))


def metadata_exclusion_reason(
    from_raw: str,
    subject: str,
    *,
    partner_emails: set[str],
    partner_domains: set[str],
) -> str | None:
    """format=metadata（差出人・件名のみ）で先に判定する除外理由。None なら full 取得へ進む。

    "self" 自分発信 / "partner" パートナー / "noise" NOISE / "purchase" 購入語 / "exception" no-reply 例外で残す（理由ではない）
    """
    from jarvis_kurashift_re_inquiry_channel import is_self_email

    _, from_email = parseaddr(from_raw or "")
    from_email = (from_email or "").lower()
    if is_self_email(from_email) or is_self_email(from_raw or ""):
        return "self"
    if is_partner_address(from_email, partner_emails, partner_domains):
        return "partner"
    if NOISE_SUBJECT_RE.search(subject or "") or is_navi_approval_notice(subject or ""):
        return "noise"
    if NOISE_FROM_RE.search(from_email) or NOISE_FROM_RE.search(from_raw or ""):
        if not is_noreply_urgent_notice(from_email, subject):
            return "noise"
    if is_kurashift_property_mail(subject, ""):
        return "purchase"
    return None


def is_kurashift_property_mail(subject: str, body: str = "") -> bool:
    """物件紹介・購入メールか（KURASHIFT 評価対象のシグナル）。

    Jarvis general からは非パートナー分を除外する用途。
    パートナー差出でもシグナル自体は真になりうる（KURASHIFT 側で別途取込）。
    """
    blob = f"{subject or ''}\n{(body or '')[:1200]}"
    return bool(RE_PURCHASE_MAIL_RE.search(blob))


def classify_general_kind(
    subject: str,
    body: str = "",
    from_email: str = "",
    *,
    list_unsubscribe: bool = False,
    replied_before: bool = True,
) -> str:
    """general 取込の kind: mail（要確認）| skim（要約用）。

    依頼語（ご確認・お願い）は自動送信にも必ず入るため、人が書いたメールだけを mail にする
    （jarvis_mail_human.looks_human_mail。2026-11-04: 依頼語判定ではカード・銀行・販促が要対応に並んでいた）。

    IMP-001: List-Unsubscribe ヘッダつき かつ 過去にこちらから返信していない差出人は skim に落とす。
    ただし no-reply の要対応通知（#723）と強い判断語（#661/#662）は先に当たるので従来どおり mail。
    replied_before の既定は True（取れない時は従来どおり上げる側）。
    """
    if is_must_see_notice(subject):
        return "mail"
    if NOISE_FROM_RE.search(from_email or ""):
        # no-reply 系でも件名に強い要対応語があれば残す（販促・新規登録は除く）
        return "mail" if is_noreply_urgent_notice(from_email, subject) else "skim"
    from jarvis_mail_human import has_strong_action_signal, looks_human_mail

    if has_strong_action_signal(from_email, subject, body):
        return "mail"
    if list_unsubscribe and not replied_before:
        return "skim"
    # 強い判断語（承認・ご返信など）があれば人判定が偽でも残す（NOISE_FROM は上で除外済み）
    return "mail" if looks_human_mail(from_email, subject, body) else "skim"


from jarvis_mail_human import is_navi_approval_notice  # noqa: E402
from jarvis_mail_account import detect_to_account  # noqa: E402  アイテム443: 宛先が m19m かの見分け


def has_replied_to_sender(service, from_email: str) -> bool:
    """こちらから from_email 宛に送ったことがあるか。確実に取れない時は True（従来どおり上げる）。"""
    addr = (from_email or "").strip().lower()
    if not addr or "@" not in addr:
        return True
    try:
        r = (
            service.users()
            .messages()
            .list(userId="me", q=f"in:sent to:{addr}", maxResults=1)
            .execute()
        )
        return bool(r.get("messages"))
    except Exception:
        return True


def resolve_contact_yaml(explicit: Path | None = None) -> Path:
    if explicit and explicit.is_file():
        return explicit
    ci = (
        REPO
        / "215_kamiooya/C1_cursor/1b_Cursorマニュアル/連絡先一覧.snapshot.yaml"
    )
    if DEFAULT_CONTACT_YAML.is_file():
        return DEFAULT_CONTACT_YAML
    if ci.is_file():
        return ci
    return DEFAULT_CONTACT_YAML


def mail_routing_bucket(
    from_email: str,
    subject: str,
    body: str = "",
    *,
    partner_emails: set[str] | None = None,
    partner_domains: set[str] | None = None,
    contact_yaml: Path | None = None,
) -> str:
    """振り分けバケット（Jarvis 用）: partner | kurashift_purchase | general。

    - partner: 連絡先一覧 → Jarvis パートナー（KURASHIFT 併載は別スクリプト）
    - kurashift_purchase: 非パートナーの物件紹介 → general に載せない
    - general: その他 → mail/skim 振り分け
    """
    emails = partner_emails
    domains = partner_domains
    if emails is None or domains is None:
        emails, domains = load_partner_filters(resolve_contact_yaml(contact_yaml))
    if is_partner_address(from_email, emails, domains):
        return "partner"
    if is_kurashift_property_mail(subject, body):
        return "kurashift_purchase"
    return "general"


def skip_pending_kurashift_property_triage(
    sb: Any,
    *,
    mark_gmail_read: bool = False,
    dry_run: bool = False,
    limit: int = 200,
    contact_yaml: Path | None = None,
) -> dict[str, Any]:
    """general pending のうち「非パートナーの物件紹介」だけ skipped。

    - lane=partner は一切触らない
    - from_email が連絡先一覧のパートナーなら触らない（誤って general に居ても保護）
    - **既定で Gmail は既読にしない**（KURASHIFT 取込時が本線。除外＝未読残し）
    """
    emails, domains = load_partner_filters(resolve_contact_yaml(contact_yaml))
    resp = (
        sb.table("triage_items")
        .select(
            "id,subject,original_body,summary,gmail_message_id,account,"
            "payload,status,lane,from_email,partner"
        )
        .eq("status", "pending")
        .eq("lane", "general")
        .limit(limit)
        .execute()
    )
    rows = resp.data or []
    skipped_ids: list[str] = []
    protected_partner: list[str] = []
    read_ok = 0
    read_fail = 0
    now = datetime.now(JST).isoformat()

    for row in rows:
        subject = row.get("subject") or ""
        body = row.get("original_body") or row.get("summary") or ""
        from_email = (row.get("from_email") or "").strip()
        bucket = mail_routing_bucket(
            from_email,
            subject,
            str(body),
            partner_emails=emails,
            partner_domains=domains,
        )
        if bucket == "partner":
            protected_partner.append(str(row.get("id") or ""))
            continue
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if payload.get("re_vendor_reply") or payload.get("vendor_id"):
            continue
        if bucket != "kurashift_purchase":
            continue
        rid = str(row.get("id") or "")
        if not rid:
            continue
        skipped_ids.append(rid)
        if dry_run:
            continue

        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        payload = {
            **payload,
            "kurashift_excluded_at": now,
            "kurashift_exclude_reason": "re_purchase_mail",
        }
        gid = (row.get("gmail_message_id") or "").strip()
        account = (row.get("account") or "admin").strip() or "admin"

        if mark_gmail_read and gid:
            try:
                service, _ = build_admin_gmail_service()
                if account not in ("", "admin", "mail_admin"):
                    print(
                        f"# skip mark-read non-admin account={account} id={rid}",
                        file=sys.stderr,
                    )
                else:
                    service.users().messages().modify(
                        userId="me",
                        id=gid,
                        body={"removeLabelIds": ["UNREAD"]},
                    ).execute()
                    payload["gmail_read_at"] = datetime.now(timezone.utc).isoformat()
                    read_ok += 1
            except Exception as e:
                read_fail += 1
                payload["gmail_read_error"] = str(e)[:200]
                print(f"# mark-read fail id={rid}: {e}", file=sys.stderr)

        sb.table("triage_items").update(
            {
                "status": "skipped",
                "payload": payload,
                "updated_at": now,
            }
        ).eq("id", rid).execute()

    return {
        "matched": len(skipped_ids),
        "skipped_ids": skipped_ids,
        "protected_partner_ids": protected_partner,
        "gmail_read_ok": read_ok,
        "gmail_read_fail": read_fail,
        "dry_run": dry_run,
    }


def rescue_partner_misfiled_in_general(
    sb: Any,
    *,
    dry_run: bool = False,
    limit: int = 300,
    contact_yaml: Path | None = None,
) -> dict[str, Any]:
    """general に紛れたパートナー差出を lane=partner へ戻す（status は pending 優先）。"""
    emails, domains = load_partner_filters(resolve_contact_yaml(contact_yaml))
    resp = (
        sb.table("triage_items")
        .select("id,status,from_email,subject,payload,lane")
        .eq("lane", "general")
        .limit(limit)
        .execute()
    )
    moved: list[str] = []
    now = datetime.now(JST).isoformat()
    for row in resp.data or []:
        fe = (row.get("from_email") or "").strip()
        if not is_partner_address(fe, emails, domains):
            continue
        rid = str(row.get("id") or "")
        if not rid:
            continue
        moved.append(rid)
        if dry_run:
            continue
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        payload = {
            **payload,
            "rescued_to_partner_at": now,
            "rescued_from_lane": "general",
        }
        # kurashift 除外で skipped にした誤判定は pending に戻す
        next_status = row.get("status") or "pending"
        if payload.get("kurashift_exclude_reason") and next_status == "skipped":
            next_status = "pending"
            payload.pop("kurashift_exclude_reason", None)
            payload.pop("kurashift_excluded_at", None)
        sb.table("triage_items").update(
            {
                "lane": "partner",
                "status": next_status,
                "payload": payload,
                "updated_at": now,
            }
        ).eq("id", rid).execute()
    return {"moved": len(moved), "ids": moved, "dry_run": dry_run}


def _ensure_manual_path() -> None:
    s = str(MANUAL_DIR)
    if s not in sys.path:
        sys.path.insert(0, s)


def load_partner_filters(contact_yaml: Path) -> tuple[set[str], set[str]]:
    """(emails_lower, domains_lower)"""
    emails: set[str] = set()
    domains: set[str] = set()
    if not contact_yaml.is_file():
        return emails, domains
    data = yaml.safe_load(contact_yaml.read_text(encoding="utf-8")) or {}
    for p in data.get("partners") or []:
        if not isinstance(p, dict):
            continue
        for e in p.get("emails") or []:
            if isinstance(e, str) and "@" in e:
                emails.add(e.strip().lower())
        for d in p.get("email_domains") or []:
            if isinstance(d, str) and d.strip():
                domains.add(d.strip().lower().lstrip("@"))
    return emails, domains


def is_partner_address(addr: str, emails: set[str], domains: set[str]) -> bool:
    a = (addr or "").strip().lower()
    if not a or "@" not in a:
        return False
    if a in emails:
        return True
    dom = a.split("@", 1)[1]
    return dom in domains


def build_admin_gmail_service():
    """Returns (service, my_email).

    GHA / 明示パス:
      GMAIL_ADMIN_TOKEN_PATH … admin token JSON
      GMAIL_CREDENTIALS_PATH … credentials.json（gmail_to_yoritoori 側で参照）
    """
    _ensure_manual_path()
    from gmail_to_yoritoori import build_service_for_token  # type: ignore
    from gmail_api_scopes import (  # type: ignore
        GMAIL_SCOPES_READ_MODIFY,
        resolve_read_scopes_for_token,
    )
    import json

    token_env = (os.environ.get("GMAIL_ADMIN_TOKEN_PATH") or "").strip()
    token = Path(token_env) if token_env else (MANUAL_DIR / "token_livingsupport.json")
    if not token.is_file():
        raise RuntimeError(f"admin token missing: {token}")
    # launchd / 非対話ではブラウザ同意を開かず fail-fast（12日ハング防止）
    try:
        token_data = json.loads(token.read_text(encoding="utf-8"))
    except Exception:
        token_data = {}
    scopes = resolve_read_scopes_for_token(token_data) or list(GMAIL_SCOPES_READ_MODIFY)
    # 既読化（modify）が必要なので、readonly 単独なら modify を要求しつつ
    # 非対話ではブラウザを開かない
    if "https://www.googleapis.com/auth/gmail.modify" not in scopes:
        scopes = list(GMAIL_SCOPES_READ_MODIFY)
    service, email = build_service_for_token(
        token, scopes=scopes, open_browser=False
    )
    if not service:
        raise RuntimeError("failed to build Gmail service for admin")
    from jarvis_personal_config import personal_value  # noqa: E402

    return service, (email or personal_value("GMAIL_ADMIN_EMAIL")).lower()


def mark_gmail_read_for_items(
    items: list[dict[str, Any]],
    *,
    dry_run: bool = False,
) -> dict[str, int]:
    """トリアージ取込時の Gmail 既読（本線）。

    gmail_message_id がある行だけ UNREAD を外す。account は admin 系のみ
    （パートナー取込は gmail_to_yoritoori 側で既読）。冪等。
    """
    ok = 0
    fail = 0
    skip = 0
    service = None
    for it in items:
        # Macは保存前の候補(body)、GHAは保存行(original_body)を渡す。
        original = it if "original_body" in it else {
            "original_body": str(it.get("body") or ""),
            "payload": body_metadata(str(it.get("body") or ""), truncated=bool(it.get("body_truncated"))),
        }
        if (it.get("kind") or "mail") == "mail" and not original_ready_for_slack(original):
            skip += 1
            continue
        gid = str(it.get("gmail_message_id") or "").strip()
        if not gid:
            skip += 1
            continue
        # m19m 宛でも読む先は admin の受信箱（payload.mailbox_account）
        pl0 = it.get("payload") if isinstance(it.get("payload"), dict) else {}
        account = str(pl0.get("mailbox_account") or it.get("account") or "admin").strip() or "admin"
        if account not in ("", "admin", "mail_admin"):
            skip += 1
            continue
        if dry_run:
            ok += 1
            continue
        try:
            if service is None:
                service, _ = build_admin_gmail_service()
            service.users().messages().modify(
                userId="me",
                id=gid,
                body={"removeLabelIds": ["UNREAD"]},
            ).execute()
            ok += 1
            pl = it.get("payload")
            if isinstance(pl, dict):
                pl["gmail_read_at"] = datetime.now(timezone.utc).isoformat()
                pl["gmail_read_on"] = "ingest"
        except Exception as e:
            fail += 1
            print(
                f"# mark-read-on-ingest fail id={it.get('id')} gid={gid[:12]}: {e}",
                file=sys.stderr,
            )
    return {"ok": ok, "fail": fail, "skip": skip, "dry_run": int(dry_run)}


def _header_map(payload: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in payload.get("headers") or []:
        name = (h.get("name") or "").lower()
        if name:
            out[name] = h.get("value") or ""
    return out


def _extract_body(payload: dict, limit: int | None = None) -> str:
    def walk(part: dict) -> str:
        mime = (part.get("mimeType") or "").lower()
        body = part.get("body") or {}
        data = body.get("data")
        if data and mime.startswith("text/plain"):
            try:
                return base64.urlsafe_b64decode(data.encode("utf-8")).decode("utf-8", errors="replace")
            except Exception:
                return ""
        texts = []
        for p in part.get("parts") or []:
            t = walk(p)
            if t:
                texts.append(t)
        if texts:
            return "\n".join(texts)
        if data and mime.startswith("text/html"):
            try:
                raw = base64.urlsafe_b64decode(data.encode("utf-8")).decode("utf-8", errors="replace")
                return re.sub(r"<[^>]+>", " ", raw)
            except Exception:
                return ""
        return ""

    text = walk(payload) or ""
    return text if limit is None else text[:limit]


def _parse_internal_dt(ms: str) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000.0, tz=JST)
    except Exception:
        return None


def _fetch_threads(
    service: Any, q: str, max_threads: int
) -> tuple[list[dict], bool]:
    """threads.list を pageToken で上限まで取る。戻り値は (threads, 上限で打ち切ったか)。"""
    threads: list[dict] = []
    page_token = None
    truncated = False
    while True:
        kwargs: dict[str, Any] = {"userId": "me", "q": q, "maxResults": min(100, max_threads - len(threads))}
        if page_token:
            kwargs["pageToken"] = page_token
        resp = service.users().threads().list(**kwargs).execute()
        threads.extend(resp.get("threads") or [])
        page_token = resp.get("nextPageToken")
        if len(threads) >= max_threads:
            truncated = bool(page_token)
            break
        if not page_token:
            break
    return threads[:max_threads], truncated


def find_general_unreplied(
    *,
    contact_yaml: Path,
    lookback_days: int = 14,
    max_threads: int | None = None,
    unread_only: bool | None = None,
) -> list[dict[str, Any]]:
    """admin INBOX の未返信スレッド（パートナー除外）。"""
    from jarvis_kurashift_re_inquiry_channel import is_self_email

    service, my_email = build_admin_gmail_service()
    emails, domains = load_partner_filters(contact_yaml)
    max_threads = resolve_max_threads(max_threads)
    q = build_general_query(lookback_days, unread_only)
    threads, truncated = _fetch_threads(service, q, max_threads)

    stats = {"fetched": 0, "noise": 0, "exception": 0}
    candidates: list[dict[str, Any]] = []
    for th in threads:
        tid = th.get("id")
        if not tid:
            continue
        # 先に metadata（差出人・件名ヘッダのみ）で NOISE 等を判定し、通ったものだけ full 取得
        meta = (
            service.users()
            .threads()
            .get(userId="me", id=tid, format="metadata", metadataHeaders=["From", "Subject", "List-Unsubscribe"])
            .execute()
        )
        mmsgs = sorted(meta.get("messages") or [], key=lambda m: int(m.get("internalDate") or 0))
        if not mmsgs:
            continue
        mh = _header_map(mmsgs[-1].get("payload") or {})
        reason = metadata_exclusion_reason(
            mh.get("from", ""),
            mh.get("subject") or "",
            partner_emails=emails,
            partner_domains=domains,
        )
        if reason is not None:
            if reason == "noise":
                stats["noise"] += 1
            continue
        _, mfrom = parseaddr(mh.get("from", ""))
        if NOISE_FROM_RE.search((mfrom or "").lower()) or NOISE_FROM_RE.search(mh.get("from", "")):
            stats["exception"] += 1

        full = service.users().threads().get(userId="me", id=tid, format="full").execute()
        stats["fetched"] += 1
        msgs = full.get("messages") or []
        if not msgs:
            continue
        # chronological
        msgs_sorted = sorted(msgs, key=lambda m: int(m.get("internalDate") or 0))
        last = msgs_sorted[-1]
        payload = last.get("payload") or {}
        headers = _header_map(payload)
        from_raw = headers.get("from", "")
        _, from_email = parseaddr(from_raw)
        from_email = (from_email or "").lower()
        subject = headers.get("subject") or "(件名なし)"
        message_id_hdr = headers.get("message-id") or ""
        dt = _parse_internal_dt(str(last.get("internalDate") or "0"))
        received_at = dt.strftime("%Y/%m/%d %H:%M") if dt else ""

        body = _extract_body(payload)
        # 非パートナーの物件紹介・購入 → KURASHIFT（Jarvis 要確認から除外）
        if is_kurashift_property_mail(subject, body):
            continue

        # context: last up to 3 messages
        ctx = []
        for m in msgs_sorted[-3:]:
            p = m.get("payload") or {}
            h = _header_map(p)
            fr = parseaddr(h.get("from", ""))[1].lower()
            inbound = not is_self_email(fr)
            ctx.append(
                {
                    "received_at": (
                        _parse_internal_dt(str(m.get("internalDate") or "0")) or datetime.now(JST)
                    ).strftime("%Y/%m/%d %H:%M"),
                    "inbound": inbound,
                    "subject": h.get("subject") or subject,
                    "body": _extract_body(p, 1500),
                }
            )

        eid = hashlib.sha1(f"general|{tid}|{last.get('id')}".encode()).hexdigest()[:12]
        display_name = from_raw.split("<")[0].strip().strip('"') or from_email
        # IMP-001: ヘッダの有無（真偽）だけ使う。値（配信停止URL）は保存しない
        list_unsub = bool(headers.get("list-unsubscribe") or mh.get("list-unsubscribe"))
        replied_before = True
        if list_unsub:
            replied_before = any(not m_["inbound"] for m_ in ctx) or has_replied_to_sender(
                service, from_email
            )
        kind = classify_general_kind(
            subject,
            body,
            from_email,
            list_unsubscribe=list_unsub,
            replied_before=replied_before,
        )
        candidates.append(
            {
                "id": eid,
                "lane": "general",
                "kind": kind,
                "folder": "",
                "partner_name": display_name[:80],
                "partner": display_name[:80],
                "received_at": received_at,
                "channel": "相手から返信",
                "summary": (body or subject)[:200].replace("\n", " "),
                "subject": subject,
                "subject_norm": subject,
                "body": body,
                "inbound": True,
                "gmail": True,
                "context": ctx,
                "account": "admin",
                "to_account": detect_to_account(headers),
                "gmail_thread_id": tid,
                "gmail_message_id": last.get("id") or "",
                "from_email": from_email,
                "message_id_header": message_id_hdr,
                "list_unsubscribe": list_unsub,
                "replied_before": replied_before,
                "priority": "high" if kind == "mail" else "low",
            }
        )

    candidates.sort(key=lambda x: x.get("received_at") or "", reverse=True)
    print(
        f"取込: 候補{len(candidates)}スレッド・取得{stats['fetched']}"
        f"（list {len(threads)}）・上限打ち切り{'あり' if truncated else 'なし'}"
        f"・NOISE除外{stats['noise']}・no-reply例外で残した{stats['exception']}"
    )
    return candidates


def send_general_reply(item: dict[str, Any], body_text: str) -> dict[str, Any]:
    """Gmail API でスレッドに Reply。自動送信禁止の最終段（呼び出し元で承認済み前提）。"""
    service, my_email = build_admin_gmail_service()
    thread_id = item.get("gmail_thread_id") or ""
    to_addr = item.get("from_email") or ""
    subject = item.get("subject") or ""
    if not thread_id or not to_addr:
        raise RuntimeError("gmail_thread_id / from_email missing")
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"

    msg = MIMEText(body_text, "plain", "utf-8")
    msg["To"] = to_addr
    msg["From"] = my_email
    msg["Subject"] = subject
    mid = (item.get("message_id_header") or "").strip()
    if mid:
        msg["In-Reply-To"] = mid
        msg["References"] = mid

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    sent = (
        service.users()
        .messages()
        .send(userId="me", body={"raw": raw, "threadId": thread_id})
        .execute()
    )
    return {"id": sent.get("id"), "threadId": sent.get("threadId"), "to": to_addr, "subject": subject}
