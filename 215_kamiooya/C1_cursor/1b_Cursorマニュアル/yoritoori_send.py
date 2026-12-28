#!/usr/bin/env python3
"""
送信下書き.txt を読み取り、パートナーに送信する。
- emails あり: Gmail 返信として送信（送信添付フォルダのファイルを添付可）
- phones のみ: iMessage 送信（送信添付フォルダのファイルを添付可）

送信前にやり取り.md へ送信内容を追記してから送信する（誤送信時も何を送ろうとしたか残る）。送信成功後、送信添付フォルダのファイルは「送信添付(過去)」へ移動する。

前提:
  - メール送信時: Gmail API 設定済み（credentials.json, token.json）、gmail.send スコープ
  - iMessage 送信時: Mac で Messages が有効、自動化の許可が必要
  - Mac の場合: 送信前に Cursor/VS Code で「すべて保存」を自動実行します。初回は「ターミナル（または Cursor）が Cursor を制御することを許可しますか？」と出たら「許可」が必要です（システム環境設定 → セキュリティとプライバシー → プライバシー → アクセシビリティ or 自動化）。

使い方:
  python yoritoori_send.py --partner 立木       # phones のみ → iMessage
  python yoritoori_send.py --partner ミニテック  # emails あり → Gmail 返信
  python yoritoori_send.py --partner LEAF --via gmail
  python yoritoori_send.py --partner LEAF --via imessage
  python yoritoori_send.py --partner 立木 --dry-run
  python yoritoori_send.py --partner LEAF --via imessage --skip-confirm
  python yoritoori_send.py --partner ミニテック --check-chrline   # 送信前の CHRLINE セッション確認を実施（必要時のみ）

  送信が確定した直後（確認プロンプト承認後）、既定では CHRLINE のセッション確認は行わない。
  LINE の QR 認証が Gmail 送信中に割り込むのを避けるため、必要なときだけ --check-chrline を付ける。
  （保存トークンが有効なら QR は出ないが、切れていると QR 再認証が始まるため）
  無効化（常にスキップ）: --skip-chrline または環境変数 YORITOORI_SKIP_CHRLINE=1
"""

import argparse
import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Optional

_MAIL_AUTO = Path(__file__).resolve().parent.parent / "mail_automation"
if _MAIL_AUTO.is_dir() and str(_MAIL_AUTO) not in sys.path:
    sys.path.insert(0, str(_MAIL_AUTO))
try:
    from gmail_token_sync import save_token_json_and_sync
except ImportError:
    def save_token_json_and_sync(token_path, creds_json, *, log_prefix: str = "📎 Gmail token") -> None:
        Path(token_path).parent.mkdir(parents=True, exist_ok=True)
        Path(token_path).write_text(creds_json, encoding="utf-8")

import yaml
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email import encoders
from email.utils import getaddresses

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from yoritoori_utils import (
    find_timeline_heading,
    DRAFT_FILENAME,
    YORITOORI_FILENAME,
    make_summary,
    resolve_attach_dir,
    resolve_past_attach_dir,
)

# 設定（gmail_to_yoritoori.py と共通）
SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent.parent / "C2_ルーティン作業" / "26_パートナー社への相談"
CONTACT_YAML = BASE_DIR / "000_共通" / "連絡先一覧.yaml"
CREDENTIALS_PATH = SCRIPT_DIR / "credentials.json"
TOKEN_PATH = SCRIPT_DIR / "token.json"

from gmail_api_scopes import (
    GMAIL_SCOPES_215 as SCOPES,
    resolve_single_token_path_215,
    token_satisfies_215_scopes,
)
from gmail_archive_bcc import apply_archive_bcc
from gmail_to_yoritoori import (
    build_service_for_token,
    extract_email,
    extract_emails_from_header,
    personal_value,
)

# パートナー送信で試す token（admin@ は相手の From が変わるため含めない）
PARTNER_SEND_TOKEN_NAMES = ("token_estate.json", "token_m19m.json")


def trigger_editor_save_all():
    """
    Cursor / VS Code で「すべて保存」を実行し、未保存の送信下書きをディスクに書き込む。
    Mac のみ。送信前に必ず呼び、黒丸（未保存）のまま送るミスを防ぐ。
    Cursor も VS Code も起動していないときは、保存すべき編集が無いので True（2026-11-20:
    以前はここで False になり「Cursor を前面にして再実行」で送信が止まっていた）。
    """
    if sys.platform != "darwin":
        return True
    import time

    # 可能な限り「メニューから Save All」を叩く（キー割り当て変更の影響を受けにくい）
    # それが無理なら Cmd+Option+S（VS Code/Cursor のデフォルト Save All）を試す
    script = r"""
    on trySaveAll(appName)
        tell application "System Events"
            if not (exists process appName) then return false
            tell process appName
                set frontmost to true
                delay 0.3
                try
                    click menu item "Save All" of menu "File" of menu bar 1
                    return true
                on error
                end try
                try
                    click menu item "すべてを保存" of menu "ファイル" of menu bar 1
                    return true
                on error
                end try
                -- fallback: keystroke
                try
                    keystroke "s" using {command down, option down}
                    return true
                on error
                    return false
                end try
            end tell
        end tell
    end trySaveAll

    -- Cursor も VS Code も起動していなければ、未保存の編集は存在しない（保存不要で続行）
    tell application "System Events"
        if not (exists process "Cursor") and not (exists process "Code") then return "noeditor"
    end tell
    set ok to my trySaveAll("Cursor")
    if ok is false then
        set ok to my trySaveAll("Code")
    end if
    return ok
    """
    try:
        result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=8)
        time.sleep(1.0)
        return result.returncode == 0 and (result.stdout or "").strip().lower() != "false"
    except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
        return False


def load_env():
    env_path = SCRIPT_DIR / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*([^#=]+)\s*=\s*(.+?)\s*$", line)
            if m:
                key = m.group(1).strip()
                val = m.group(2).strip().strip("'\"")
                if val:
                    os.environ[key] = val


load_env()


def _find_repo_root_with_line_poc() -> Optional[Path]:
    """215 のマニュアルから git-repos 直下などをたどり、line_unofficial_poc があるルートを返す。"""
    p = SCRIPT_DIR.resolve()
    for _ in range(8):
        cand = p / "line_unofficial_poc"
        if cand.is_dir():
            return p
        if p.parent == p:
            break
        p = p.parent
    return None


def ensure_chrline_session_before_partner_send() -> None:
    """
    パートナー送信直前に CHRLINE セッションを確保する。
    保存トークンが有効なら即戻る（QRなし）。切れているときだけ requestSQR3 が動く。
    呼び出しは main 側で --skip-chrline / YORITOORI_SKIP_CHRLINE を判定済みのときのみ行う。
    """
    root = _find_repo_root_with_line_poc()
    if not root:
        print(
            "（CHRLINE: リポジトリ内に line_unofficial_poc が見つからないため、セッション確認をスキップします）",
            file=sys.stderr,
        )
        return
    poc = root / "line_unofficial_poc"
    venv_py = poc / ".venv" / "bin" / "python"
    if not venv_py.is_file():
        print(
            "（CHRLINE: line_unofficial_poc/.venv が無いため、セッション確認をスキップします）",
            file=sys.stderr,
        )
        return
    code = (
        "from chrline_client_utils import save_root_from_env, build_logged_in_client\n"
        "p = save_root_from_env()\n"
        "build_logged_in_client(p)\n"
        "print('[CHRLINE] セッション利用可能')\n"
    )
    r = subprocess.run(
        [str(venv_py), "-c", code],
        cwd=str(poc),
        text=True,
    )
    if r.returncode != 0:
        print(
            "エラー: CHRLINE（LINE 非公式）のログインに失敗しました。"
            "ターミナルで line_unofficial_poc をカレントに chrline_qr_login_poc.py を実行し、"
            "QR 認証後にもう一度お試しください。",
            file=sys.stderr,
        )
        sys.exit(1)


def _truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


credentials_path = Path(os.environ.get("GMAIL_CREDENTIALS_PATH", CREDENTIALS_PATH))
_token_default = Path(os.environ.get("GMAIL_TOKEN_PATH", TOKEN_PATH))
token_path = resolve_single_token_path_215(
    SCRIPT_DIR,
    _token_default,
    explicit_via_env=bool(os.environ.get("GMAIL_TOKEN_PATH")),
)
contact_path = Path(os.environ.get("CONTACT_LIST_PATH", CONTACT_YAML))
base_path = Path(os.environ.get("YORITOORI_BASE_PATH", BASE_DIR))


def parse_draft(draft_path):
    """送信下書き.txt をパースして (subject, body) を返す。"""
    content = draft_path.read_text(encoding="utf-8")
    lines = content.strip().split("\n")
    subject = ""
    body_lines = []

    for i, line in enumerate(lines):
        if i == 0 and re.match(r"^件名[：:]\s*(.*)$", line):
            m = re.match(r"^件名[：:]\s*(.*)$", line)
            subject = (m.group(1) or "").strip()
        else:
            body_lines.append(line)

    body = "\n".join(body_lines).strip()
    return subject, body


def _file_digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def confirm_before_send(
    partner_name: str,
    via: str,
    draft_path: Path,
    subject: str,
    body_text: str,
    attachment_names: list,
    skip_confirm: bool,
    dry_run: bool,
    *,
    to_email: str = "",
    cc: str = "",
    sender_email: str = "",
):
    """
    送信前に、実際にディスク上にある下書き内容をプレビューして確認を取る。
    - dry-run: ここで終了（送信しない）
    - skip_confirm: 何も聞かずに続行（軌道に乗ったら運用で使う）
    """
    try:
        mtime = datetime.fromtimestamp(draft_path.stat().st_mtime).strftime("%Y/%m/%d %H:%M:%S")
        digest = _file_digest(draft_path)[:12]
    except Exception:
        mtime = "不明"
        digest = "不明"

    preview_subject = subject if subject else ""
    preview_head = body_text[:600]
    if len(body_text) > 600:
        preview_head += "\n...(以下省略)..."

    print("")
    print("========== 送信前プレビュー ==========")
    print(f"  宛先: {partner_name}")
    print(f"  手段: {via}")
    if to_email:
        print(f"  To: {to_email}")
    if cc:
        print(f"  Cc: {cc}")
    if sender_email:
        print(f"  From: {sender_email}")
    print(f"  下書き: {draft_path}")
    print(f"  更新日時: {mtime}")
    print(f"  内容ハッシュ: {digest}")
    if attachment_names:
        print(f"  添付: {attachment_names}")
    if preview_subject:
        print(f"  件名: {preview_subject}")
    print("  本文（先頭）:")
    print("------------------------------------")
    print(preview_head)
    print("------------------------------------")

    if dry_run:
        print("【dry-run】送信しません。")
        return False

    if skip_confirm:
        print("（--skip-confirm 指定のため確認なしで送信を継続します）")
        return True

    if sys.stdin is None or not sys.stdin.isatty():
        print(
            "エラー: 対話入力できない環境のため、送信前確認ができません。"
            "誤送信防止のため送信を中止します。"
            "（どうしても送る場合は --skip-confirm を指定）",
            file=sys.stderr,
        )
        sys.exit(1)

    while True:
        ans = input("この内容で送信しますか？ (y/N): ").strip().lower()
        if ans in ("y", "yes"):
            return True
        if ans in ("", "n", "no"):
            print("送信を中止しました。")
            return False
        print("入力が不正です。y / N で入力してください。")


def phone_to_imessage_formats(phone):
    """電話番号を Messages が受け付ける形式のリストに変換。複数形式を試す。"""
    digits = re.sub(r"\D", "", phone)
    if not digits:
        return []
    forms = [phone]
    if digits.startswith("0") and len(digits) >= 10:
        e164 = "+81" + digits.lstrip("0")
        if e164 not in forms:
            forms.append(e164)
    elif digits.startswith("81") and len(digits) >= 11:
        e164 = "+" + digits
        if e164 not in forms:
            forms.append(e164)
    return forms


def stage_imessage_attachments(attachment_paths: list[Path]) -> list[Path]:
    """
    iMessage 送信用に添付をローカルへステージする。
    - ファイル名の ':' は Messages がパス区切りと誤解するため '-' に置換
    - OneDrive 等のクラウドパスはサンドボックスで読めないことがあるため /tmp へコピー
    """
    if not attachment_paths:
        return []
    staging = Path(tempfile.gettempdir()) / "yoritoori_imessage_attach"
    staging.mkdir(parents=True, exist_ok=True)
    staged: list[Path] = []
    for src in attachment_paths:
        safe_name = src.name.replace(":", "-")
        dest = staging / safe_name
        shutil.copy2(src, dest)
        staged.append(dest)
    return staged


def send_imessage(phone, body_text, attachment_paths=None):
    """AppleScript で iMessage を送信。本文＋添付ファイル。成功で True。"""
    if attachment_paths is None:
        attachment_paths = []
    phone_esc = phone.replace("\\", "\\\\").replace('"', '\\"')
    parts = [p.replace("\\", "\\\\").replace('"', '\\"') for p in body_text.split("\n")]
    msg_expr = " & return & ".join(f'"{p}"' for p in parts) if parts else '""'

    staged_paths = stage_imessage_attachments(attachment_paths)

    file_blocks = []
    for path in staged_paths:
        posix_path = str(path.resolve())
        path_esc = posix_path.replace("\\", "\\\\").replace('"', '\\"')
        file_blocks.append(
            f'''        set attachRef to (POSIX file "{path_esc}") as alias
        send attachRef to targetBuddy
        delay 1.0'''
        )

    file_section = "\n".join(file_blocks) if file_blocks else ""

    text_block = ""
    if body_text.strip():
        text_block = f'''        set msg to {msg_expr}
        send msg to targetBuddy
        delay 1.0
'''

    script = f'''tell application "Messages"
        set targetService to 1st service whose service type = iMessage
        set targetBuddy to buddy "{phone_esc}" of targetService
{text_block}{file_section}
    end tell'''
    result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        if err:
            print(f"  iMessage AppleScript エラー: {err}", file=sys.stderr)
    return result.returncode == 0


def find_partner(partners, name_or_folder):
    """name または folder でパートナーを検索。"""
    name_or_folder = (name_or_folder or "").strip()
    for p in partners:
        if p.get("name") == name_or_folder or p.get("folder") == name_or_folder:
            return p
    return None


def _partner_send_token_paths() -> list[Path]:
    """パートナー返信に使う token（個人 Gmail のみ）。"""
    explicit = os.environ.get("GMAIL_TOKEN_PATH", "").strip()
    if explicit:
        return [Path(explicit)]
    paths = []
    for name in PARTNER_SEND_TOKEN_NAMES:
        p = SCRIPT_DIR / name
        if p.is_file():
            paths.append(p)
    return paths


def resolve_partner_gmail_service(partner_emails, email_domains=None, prefer_subject=None):
    """
    パートナーとの既存スレッドがある個人 Gmail を選び (service, sender_email, ref_info) を返す。
    スレッドがなければ token_estate.json を優先（既定）。
    """
    if not credentials_path.exists():
        print("エラー: credentials.json が見つかりません", file=sys.stderr)
        sys.exit(1)

    token_paths = _partner_send_token_paths()
    if not token_paths:
        print("エラー: パートナー送信用 token（token_estate.json 等）が見つかりません", file=sys.stderr)
        sys.exit(1)

    # estate が readonly 単独だと送信スコープ不足で毎回ブラウザ同意になる。
    # 非対話では先に止めて、対話時だけ同意フローを開く。
    interactive = sys.stdin is not None and sys.stdin.isatty()
    open_browser = interactive

    fallback_service = None
    fallback_email = ""

    for tpath in token_paths:
        try:
            # パートナー送信は estate 優先。login_hint でアカウント取り違えを減らす。
            if tpath.name == "token_estate.json" and not os.environ.get("GMAIL_LOGIN_HINT"):
                hint = personal_value("GMAIL_ESTATE_EMAIL")
                if hint:
                    os.environ["GMAIL_LOGIN_HINT"] = hint
                else:
                    # 有効な token での送信はそのまま。再同意だけは別アカウントを選びうるので開かない。
                    print(
                        "警告: 変数 GMAIL_ESTATE_EMAIL が未設定です（.env.jarvis_private に設定）。"
                        "再同意が必要な時はブラウザを開かずに止めます。",
                        file=sys.stderr,
                    )
                    open_browser = False
            service, email_addr = build_service_for_token(
                tpath, open_browser=open_browser
            )
        except RuntimeError as e:
            print(f"エラー: {e}", file=sys.stderr)
            print(
                "是正: estate をフルスコープで再同意してください。\n"
                "  cd ~/git-repos/215_kamiooya/C1_cursor/1b_Cursorマニュアル && \\\n"
                f"  GMAIL_LOGIN_HINT={personal_value('GMAIL_ESTATE_EMAIL')} \\\n"
                "  ~/selenium_env/venv/bin/python -c \"from pathlib import Path; "
                "from gmail_to_yoritoori import build_service_for_token, credentials_path; "
                "build_service_for_token(Path('token_estate.json'), open_browser=True)\"",
                file=sys.stderr,
            )
            sys.exit(1)
        if not fallback_service:
            fallback_service = service
            fallback_email = email_addr
        ref_info = get_latest_message_from_partner(
            service,
            partner_emails,
            email_domains=email_domains,
            prefer_subject=prefer_subject,
        )
        if ref_info:
            print(f"  送信元 Gmail: {email_addr}（既存スレッドあり）")
            return service, email_addr, ref_info

    print(f"  送信元 Gmail: {fallback_email}（既定・新規またはスレッド未検出）")
    return fallback_service, fallback_email, None


def _normalize_subject_for_match(subject: str) -> str:
    s = (subject or "").strip()
    while True:
        n = re.sub(r"^(re|fwd|fw)\s*:\s*", "", s, flags=re.IGNORECASE).strip()
        if n == s:
            break
        s = n
    return s.lower()


def get_latest_message_from_partner(service, partner_emails, email_domains=None, prefer_subject=None):
    """
    パートナーからの直近メールを取得。
    threadId, message_id, subject, from/to/cc, message_id_header を返す。
    prefer_subject があれば件名一致を優先（Re: 除去して比較）。
    """
    parts = [f"from:{e}" for e in (partner_emails or []) if e]
    for d in email_domains or []:
        nd = (d or "").strip().lower().lstrip("@")
        if nd:
            parts.append(f"from:@{nd}")
    if not parts:
        return None
    from_query = " OR ".join(parts)
    query = f"({from_query}) newer_than:90d"
    max_results = 25 if prefer_subject else 1
    result = service.users().messages().list(userId="me", q=query, maxResults=max_results).execute()
    messages = result.get("messages", [])
    if not messages:
        return None

    want = _normalize_subject_for_match(prefer_subject) if prefer_subject else ""

    def _load_ref(msg_meta):
        full = service.users().messages().get(userId="me", id=msg_meta["id"], format="full").execute()
        headers = full.get("payload", {}).get("headers", [])
        subject = next((h["value"] for h in headers if h["name"].lower() == "subject"), "")
        from_h = next((h["value"] for h in headers if h["name"].lower() == "from"), "")
        to_h = next((h["value"] for h in headers if h["name"].lower() == "to"), "")
        cc_h = next((h["value"] for h in headers if h["name"].lower() == "cc"), "")
        msg_id_header = None
        for h in headers:
            if h["name"].lower() == "message-id":
                msg_id_header = h["value"]
                break
        return {
            "thread_id": full.get("threadId", ""),
            "message_id": msg_meta["id"],
            "subject": subject,
            "from": from_h,
            "to": to_h,
            "cc": cc_h,
            "message_id_header": msg_id_header or f"<{msg_meta['id']}@mail.gmail.com>",
        }

    if want:
        for msg in messages:
            ref = _load_ref(msg)
            if _normalize_subject_for_match(ref.get("subject", "")) == want:
                return ref

    return _load_ref(messages[0])


def build_reply_all_recipients(ref_info, sender_email: str, fallback_to: str) -> tuple[str, str]:
    """
    Reply-All 風: To = 相手 From、Cc = 元 To+Cc から自分と To を除いた残り。
    スレッド未検出時は fallback_to のみ。
    """
    if not ref_info:
        return (fallback_to or "").strip().lower(), ""

    to_email = extract_email(ref_info.get("from") or "") or (fallback_to or "").strip().lower()
    our = set()
    if sender_email:
        our.add(sender_email.strip().lower())

    participants = []
    for addr in extract_emails_from_header(ref_info.get("to") or "") + extract_emails_from_header(
        ref_info.get("cc") or ""
    ):
        al = addr.strip().lower()
        if not al or al in our or al == to_email:
            continue
        if al not in participants:
            participants.append(al)

    cc = ", ".join(participants)
    return to_email, cc


ATTACHMENT_EXCLUDE_NAMES = {".gitkeep", ".DS_Store"}


def collect_attachment_files(attach_dir):
    """送信添付フォルダ内のファイルを列挙。.gitkeep / .DS_Store は送信対象から除外する。"""
    attach_dir.mkdir(parents=True, exist_ok=True)
    return [f for f in attach_dir.iterdir() if f.is_file() and f.name not in ATTACHMENT_EXCLUDE_NAMES]


def _normalize_mail_addresses(header_value: str) -> str:
    """Gmail API 向けに Cc 等をアドレスのみへ正規化する。"""
    if not (header_value or "").strip():
        return ""
    return ", ".join(addr for _, addr in getaddresses([header_value]) if addr)


def build_reply_message(
    to_email,
    subject,
    body_text,
    ref_info,
    attachment_paths,
    *,
    cc: str = "",
    sender_email: str | None = None,
):
    """返信用の MIME メッセージを構築。"""
    msg = MIMEMultipart()
    msg["To"] = to_email
    msg["Subject"] = subject
    if cc:
        msg["Cc"] = cc
    if apply_archive_bcc(msg, sender_email):
        pass  # Bcc 控え（個人 Gmail → admin@）

    if ref_info and ref_info.get("message_id_header"):
        msg["In-Reply-To"] = ref_info["message_id_header"]
        msg["References"] = ref_info["message_id_header"]

    msg.attach(MIMEText(body_text, "plain", "utf-8"))

    for path in attachment_paths:
        ctype, _ = mimetypes.guess_type(str(path))
        if ctype is None:
            ctype = "application/octet-stream"
        maintype, subtype = ctype.split("/", 1)
        with open(path, "rb") as f:
            part = MIMEBase(maintype, subtype)
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", "attachment", filename=path.name)
        msg.attach(part)

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    return {"raw": raw, "bcc": msg.get("Bcc") or ""}


def append_sent_to_yoritoori(folder_path, partner_name, subject, body, attachment_names):
    """やり取り.md に送信履歴を追記。"""
    md_path = base_path / folder_path / YORITOORI_FILENAME
    if not md_path.exists():
        print(f"{YORITOORI_FILENAME} が見つかりません: {md_path}", file=sys.stderr)
        return False

    date_str = datetime.now().strftime("%Y/%m/%d %H:%M")
    summary = subject if (subject and subject != "（件名を記入）") else make_summary(body)
    subject_block = f"**件名**: {subject}\n" if subject else ""
    attach_block = ""
    if attachment_names:
        attach_block = "\n**添付ファイル**: " + ", ".join(attachment_names) + "\n"

    block = f"""

### {date_str}｜{partner_name}｜自分から送信｜{summary}

{subject_block}{body}{attach_block}

---
"""
    content = md_path.read_text(encoding="utf-8")
    marker = "## やり取り（時系列）"
    if find_timeline_heading(content) >= 0:
        after_marker = content[find_timeline_heading(content) :]
        m = re.search(r"\n\n### [12]\d{3}/\d{2}/\d{2}", after_marker)
        if m:
            pos = find_timeline_heading(content) + m.start() + 2
            content = content[:pos] + block.strip() + "\n\n" + content[pos:]
        else:
            pos = find_timeline_heading(content) + len(marker)
            content = content[:pos].rstrip() + "\n\n" + block.strip() + "\n\n" + content[pos:].lstrip()
    else:
        content += block
    md_path.write_text(content, encoding="utf-8")
    return True


def move_attachments_to_past(attach_dir, attachment_paths):
    """送信添付フォルダ内のファイルを「送信添付(過去)」へ移動する。"""
    if not attachment_paths:
        return
    past_dir = resolve_past_attach_dir(attach_dir.parent)
    past_dir.mkdir(parents=True, exist_ok=True)
    for path in attachment_paths:
        if path.is_file():
            dest = past_dir / path.name
            if dest.exists():
                stem, suffix = path.stem, path.suffix
                for i in range(1, 100):
                    dest = past_dir / f"{stem}_{i}{suffix}"
                    if not dest.exists():
                        break
            shutil.move(str(path), str(dest))
            print(f"  添付を移動: {path.name} → {past_dir.name}/")


def run_imessage_flow(partner, folder_path, partner_name, draft_path, body_text, dry_run):
    """phones のみのパートナー向け iMessage 送信。送信添付フォルダ内のファイルも添付。"""
    phones = [p.strip() for p in partner.get("phones", []) if p.strip()]
    if not phones:
        print(f"エラー: {partner_name} に電話番号が登録されていません。", file=sys.stderr)
        sys.exit(1)

    phone = phones[0]
    formats = phone_to_imessage_formats(phone)

    attach_dir = resolve_attach_dir(base_path / folder_path)
    attachment_paths = collect_attachment_files(attach_dir)
    attachment_names = [p.name for p in attachment_paths]

    if dry_run:
        return

    append_sent_to_yoritoori(folder_path, partner_name, "（iMessage）", body_text, attachment_names)
    print("送信下書きの内容をやり取りに保存しました。")

    last_err = None
    for fmt in formats:
        if send_imessage(fmt, body_text, attachment_paths):
            print(f"iMessage 送信しました: {partner_name} ({phone})")
            if attachment_names:
                print(f"  添付: {', '.join(attachment_names)}")
            move_attachments_to_past(attach_dir, attachment_paths)
            return
        last_err = f"形式 {fmt} で送信失敗"
    print(f"エラー: iMessage 送信に失敗しました。{last_err}", file=sys.stderr)
    print("※やり取りには送信内容を追記済みです。送信のみ失敗しています。", file=sys.stderr)
    sys.exit(1)


def prepare_gmail_reply(partner, draft_subject: str):
    """
    送信先 To/Cc・件名・Gmail サービスを解決する（確認プレビュー用にも使う）。
    戻り値: dict(service, sender_email, ref_info, to_email, cc, use_subject)
    """
    emails = [e.lower().strip() for e in partner.get("emails", []) if e]
    domains = [(d or "").strip().lower().lstrip("@") for d in (partner.get("email_domains") or []) if d]
    use_subject = draft_subject if draft_subject and draft_subject != "（件名を記入）" else None

    service, sender_email, ref_info = resolve_partner_gmail_service(
        emails,
        email_domains=domains,
        prefer_subject=use_subject,
    )

    if not ref_info:
        if not use_subject:
            print(
                f"エラー: {partner.get('name')} 宛の直近90日以内のメールが見つかりません。"
                " 送信下書きの1行目（件名）を記入してください。",
                file=sys.stderr,
            )
            sys.exit(1)
        print("  ※直近90日以内の受信メールがないため、新規メールとして送信します。")
    elif not use_subject:
        orig_subject = ref_info.get("subject", "")
        if orig_subject and not orig_subject.strip().upper().startswith("RE:"):
            use_subject = f"Re: {orig_subject}"
        else:
            use_subject = orig_subject or "Re:"
    if not use_subject:
        use_subject = "Re:"

    fallback_to = emails[0] if emails else ""
    to_email, cc = build_reply_all_recipients(ref_info, sender_email, fallback_to)
    if not to_email:
        print(f"エラー: {partner.get('name')} の送信 To を解決できません。emails を確認してください。", file=sys.stderr)
        sys.exit(1)

    cc = _normalize_mail_addresses(cc) if cc else ""
    return {
        "service": service,
        "sender_email": sender_email,
        "ref_info": ref_info,
        "to_email": to_email,
        "cc": cc,
        "use_subject": use_subject,
    }


def run_gmail_flow(partner, folder_path, partner_name, draft_path, subject, body_text, dry_run, prep=None):
    """emails ありのパートナー向け Gmail 返信送信。"""
    if prep is None:
        prep = prepare_gmail_reply(partner, subject)

    service = prep["service"]
    sender_email = prep["sender_email"]
    ref_info = prep["ref_info"]
    to_email = prep["to_email"]
    cc = prep["cc"]
    use_subject = prep["use_subject"]

    attach_dir = resolve_attach_dir(base_path / folder_path)
    attachment_paths = collect_attachment_files(attach_dir)
    attachment_names = [p.name for p in attachment_paths]

    # YORITOORI_EXTRA_CC は YORITOORI_EXTRA_CC_PARTNER で対象パートナーを明示した
    # ときだけ適用する（環境変数が残ったまま別パートナーへ CC される事故を防ぐ）。
    extra_cc = os.environ.get("YORITOORI_EXTRA_CC", "").strip()
    if extra_cc:
        cc_partner = os.environ.get("YORITOORI_EXTRA_CC_PARTNER", "").strip()
        if not cc_partner or (
            cc_partner not in folder_path and cc_partner not in partner_name
        ):
            print(
                "  ※YORITOORI_EXTRA_CC は無視しました"
                f"（YORITOORI_EXTRA_CC_PARTNER='{cc_partner}' が"
                f" 送信先 {partner_name} と一致しません）。",
                file=sys.stderr,
            )
            extra_cc = ""
    if extra_cc:
        merged = ", ".join(x for x in (cc, extra_cc) if x)
        parts = []
        seen = set()
        for addr in re.split(r"[,;]\s*", merged):
            a = addr.strip()
            if a and a.lower() not in seen:
                seen.add(a.lower())
                parts.append(a)
        cc = _normalize_mail_addresses(", ".join(parts))
    message_dict = build_reply_message(
        to_email,
        use_subject,
        body_text,
        ref_info,
        attachment_paths,
        cc=cc,
        sender_email=sender_email,
    )
    send_body = {"raw": message_dict["raw"]}
    if ref_info:
        send_body["threadId"] = ref_info["thread_id"]

    if dry_run:
        return

    append_sent_to_yoritoori(folder_path, partner_name, use_subject, body_text, attachment_names)
    print("送信下書きの内容をやり取りに保存しました。")

    try:
        service.users().messages().send(userId="me", body=send_body).execute()
        print(f"送信しました: {partner_name} ({to_email})")
        print(f"  From: {sender_email}")
        if message_dict.get("bcc"):
            print(f"  Bcc（admin@控え）: {message_dict['bcc']}")
        if cc:
            print(f"  Cc: {cc}")
        if attachment_names:
            print(f"  添付: {', '.join(attachment_names)}")
        move_attachments_to_past(attach_dir, attachment_paths)
    except Exception as e:
        print(f"送信エラー: {e}", file=sys.stderr)
        print("※やり取りには送信内容を追記済みです。送信のみ失敗しています。", file=sys.stderr)
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(description="送信下書きをパートナーに送信")
    parser.add_argument("--partner", required=True, help="パートナー名またはフォルダ名（例: 立木, ミニテック）")
    parser.add_argument("--via", choices=["auto", "gmail", "imessage"], default="auto")
    parser.add_argument("--skip-confirm", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--check-chrline",
        action="store_true",
        help="送信前に CHRLINE セッションを確認する（保存トークン無効だと QR 認証が走るため、必要時のみ推奨）",
    )
    parser.add_argument(
        "--skip-chrline",
        action="store_true",
        help="送信前の CHRLINE セッション確認・再ログインをしない（既定でも実施しないが、明示スキップしたい場合用）",
    )
    parser.add_argument("--move-attachments-only", action="store_true")
    args = parser.parse_args()

    config = yaml.safe_load(contact_path.read_text(encoding="utf-8"))
    partners = config.get("partners", [])

    partner = find_partner(partners, args.partner)
    if not partner:
        print(f"エラー: パートナー '{args.partner}' が見つかりません。", file=sys.stderr)
        sys.exit(1)

    emails = [e.lower().strip() for e in partner.get("emails", [])]
    phones = [p.strip() for p in partner.get("phones", []) if p.strip()]
    email_domains = [d for d in (partner.get("email_domains") or []) if d]

    if not emails and not phones and not email_domains:
        print(f"エラー: {partner.get('name', args.partner)} にメールアドレスも電話番号も登録されていません。", file=sys.stderr)
        sys.exit(1)

    folder_path = partner["folder"]
    partner_name = partner["name"]
    draft_path = base_path / folder_path / DRAFT_FILENAME

    if args.move_attachments_only:
        attach_dir = resolve_attach_dir(base_path / folder_path)
        attachment_paths = collect_attachment_files(attach_dir)
        if not attachment_paths:
            print(f"送信添付フォルダにファイルがありません: {attach_dir}")
            return
        move_attachments_to_past(attach_dir, attachment_paths)
        print(f"送信添付(過去)へ {len(attachment_paths)} 件移動しました。")
        return

    if not draft_path.exists():
        print(f"エラー: {DRAFT_FILENAME} が見つかりません: {draft_path}", file=sys.stderr)
        sys.exit(1)

    if not trigger_editor_save_all():
        print(
            "エラー: Cursor/VS Code の「すべて保存」に失敗しました。下書きが古いまま送信されるのを防ぐため、送信を中止します。",
            file=sys.stderr,
        )
        sys.exit(1)
    print("送信下書きを保存しました。（Cursor/VS Code の「すべて保存」を実行）")

    subject, body_text = parse_draft(draft_path)
    if not body_text.strip():
        print("エラー: 送信下書きが空です。", file=sys.stderr)
        sys.exit(1)

    chosen_via = args.via
    if chosen_via == "auto" and (emails or email_domains) and phones:
        if sys.stdin is None or not sys.stdin.isatty():
            print(
                f"エラー: {partner_name} はメール/電話の両方が登録されています。非対話環境のため自動選択できません。 --via gmail または --via imessage を指定してください。",
                file=sys.stderr,
            )
            sys.exit(1)
        while True:
            print(f"{partner_name} は送信手段を選べます。どちらで送りますか？")
            print("  1) Gmail（メール返信）")
            print("  2) iMessage")
            choice = input("選択 (1/2): ").strip()
            if choice == "1":
                chosen_via = "gmail"
                break
            if choice == "2":
                chosen_via = "imessage"
                break
            print("入力が不正です。1 または 2 を入力してください。")
    elif chosen_via == "auto":
        chosen_via = "gmail" if (emails or email_domains) else "imessage"

    if chosen_via == "gmail" and not emails and not email_domains:
        print(
            f"エラー: {partner_name} にメールアドレスが登録されていません。Gmail 返信には emails または email_domains が必要です。contacts を修正するか --via imessage を指定してください。",
            file=sys.stderr,
        )
        sys.exit(1)
    if chosen_via == "imessage" and not phones:
        print(
            f"エラー: {partner_name} に電話番号が登録されていません。iMessage には phones が必要です。contacts を修正するか --via gmail を指定してください。",
            file=sys.stderr,
        )
        sys.exit(1)

    attach_dir = resolve_attach_dir(base_path / folder_path)
    attachment_paths = collect_attachment_files(attach_dir)
    attachment_names = [p.name for p in attachment_paths]

    gmail_prep = None
    confirm_subject = subject if chosen_via == "gmail" else "（iMessage）"
    confirm_to = ""
    confirm_cc = ""
    confirm_from = ""
    if chosen_via == "gmail":
        gmail_prep = prepare_gmail_reply(partner, subject)
        confirm_subject = gmail_prep["use_subject"]
        confirm_to = gmail_prep["to_email"]
        confirm_cc = gmail_prep["cc"]
        confirm_from = gmail_prep["sender_email"]

    via_label = "Gmail（メール返信）" if chosen_via == "gmail" else "iMessage"
    if not confirm_before_send(
        partner_name=partner_name,
        via=via_label,
        draft_path=draft_path,
        subject=confirm_subject,
        body_text=body_text,
        attachment_names=attachment_names,
        skip_confirm=args.skip_confirm,
        dry_run=args.dry_run,
        to_email=confirm_to,
        cc=confirm_cc,
        sender_email=confirm_from,
    ):
        return

    # CHRLINE セッション確認は、Gmail 送信中に QR 認証が割り込むのを避けるため既定OFF。
    # 必要なときだけ --check-chrline。強制スキップは --skip-chrline または YORITOORI_SKIP_CHRLINE=1（ここで判定）。
    want_chrline_check = (
        (not args.skip_chrline)
        and args.check_chrline
        and not _truthy_env("YORITOORI_SKIP_CHRLINE")
    )
    if want_chrline_check:
        ensure_chrline_session_before_partner_send()

    if chosen_via == "gmail":
        run_gmail_flow(
            partner, folder_path, partner_name, draft_path, subject, body_text, args.dry_run, prep=gmail_prep
        )
        return
    run_imessage_flow(partner, folder_path, partner_name, draft_path, body_text, args.dry_run)


if __name__ == "__main__":
    main()
