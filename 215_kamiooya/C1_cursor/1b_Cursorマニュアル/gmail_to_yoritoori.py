#!/usr/bin/env python3
"""
Gmail の未読メールを取得し、送信元メールアドレスで連絡先一覧と照合。
マッチした場合、該当フォルダの やり取り.md に「相手から返信」として追記する。
添付ファイルは該当フォルダ内の「添付」サブフォルダに保存する。

※ 開封済み（既読）メールも「漏れ確認」で拾われる。先に開封してから実行しても問題ない。

--include-sent 指定時は、送信トレイ（SENT）からパートナーあてのメールを取得し、
やり取り.md に「自分から送信」として追記する（受信と同様の仕様で送信履歴を残す）。

照合（先勝ち）:
  1. From ∈ emails
  2. From のドメイン ∈ email_domains（例: leaf-eco.com）
  3. To/Cc に to_name_hints（例: LEAF / リーフ / leaf-eco）

※ From が自分（estate / admin / m19m / 法人ドメイン）のときは受信追記しない。
  estate 送信の BCC 控えが to_name_hints で「相手から返信」になるのを防ぐ
  （送信履歴は SENT 経路の「自分から送信」が正）。

email_domains で拾った新規 From は、既定で連絡先一覧.yaml の emails へ自動追記
（無効化: --no-learn-emails または YORITOORI_LEARN_EMAILS=0）。

前提:
  - Gmail API 設定済み（credentials.json, token.json）
  - 連絡先一覧.yaml にメールアドレスまたは email_domains / to_name_hints を登録済み
  - pip install -r requirements_gmail.txt 済み

使い方:
  python gmail_to_yoritoori.py                    # 未読を処理→漏れ確認（既読で未登録も追加）
  python gmail_to_yoritoori.py --include-read    # 漏れのみ（既読で未登録を追加）
  python gmail_to_yoritoori.py --include-sent    # 送信トレイをやり取りに追記（漏れのみ追加）
  python gmail_to_yoritoori.py --add-at "2026-02-11 14:30"  # 指定時刻（日本時間）のメールを追加
  python gmail_to_yoritoori.py --no-learn-emails # ドメイン新規アドレスの YAML 追記をしない
"""

import argparse
import base64
import email.utils as email_utils
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

_MAIL_AUTO = Path(__file__).resolve().parent.parent / "mail_automation"
if _MAIL_AUTO.is_dir() and str(_MAIL_AUTO) not in sys.path:
    sys.path.insert(0, str(_MAIL_AUTO))
try:
    from gmail_token_sync import save_token_json_and_sync
except ImportError:
    def save_token_json_and_sync(token_path, creds_json, *, log_prefix: str = "📎 Gmail token") -> None:
        Path(token_path).parent.mkdir(parents=True, exist_ok=True)
        Path(token_path).write_text(creds_json, encoding="utf-8")

# メール日付・表示・比較はすべて日本時間で統一（OSのタイムゾーンに依存しない）
JST = ZoneInfo("Asia/Tokyo")

_REPO_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
if str(_REPO_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_REPO_SCRIPTS))
from jarvis_personal_config import personal_value

import yaml
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# 設定
SCRIPT_DIR = Path(__file__).resolve().parent
from yoritoori_utils import default_yoritoori_base_dir, mirror_yoritoori_md_to_gitrepos

BASE_DIR = default_yoritoori_base_dir()
CONTACT_YAML = BASE_DIR / "000_共通" / "連絡先一覧.yaml"
CREDENTIALS_PATH = SCRIPT_DIR / "credentials.json"
TOKEN_PATH = SCRIPT_DIR / "token.json"

from gmail_api_scopes import (
    GMAIL_SCOPES_215 as SCOPES,
    GMAIL_SCOPES_READ_MODIFY,
    merge_gmail_scopes_for_persist,
    resolve_read_scopes_for_token,
    resolve_scopes_for_oauth_flow,
    token_satisfies_215_scopes,
    token_satisfies_read_modify_scopes,
    token_satisfies_scopes,
)


def load_env():
    env_path = SCRIPT_DIR / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            m = re.match(r'^\s*([^#=]+)\s*=\s*(.+?)\s*$', line)
            if m:
                key = m.group(1).strip()
                val = m.group(2).strip().strip('"\'')
                if val:
                    os.environ[key] = val


load_env()

credentials_path = Path(os.environ.get("GMAIL_CREDENTIALS_PATH", CREDENTIALS_PATH))
token_path = Path(os.environ.get("GMAIL_TOKEN_PATH", TOKEN_PATH))
contact_path = Path(os.environ.get("CONTACT_LIST_PATH", CONTACT_YAML))
base_path = Path(os.environ.get("YORITOORI_BASE_PATH", BASE_DIR))


def resolve_token_paths():
    """
    Gmail の取得元アカウントを複数指定する。
    - GMAIL_TOKEN_PATHS: カンマ区切りで token.json のパスを指定
    - 未指定かつ token_livingsupport.json あり: **admin@ 単独**（転送集約後の既定）
    - GMAIL_LEGACY_MULTI_ACCOUNTS=1: 旧運用（estate + m19m + livingsupport 等をすべて走査）
    """
    raw = os.environ.get("GMAIL_TOKEN_PATHS", "").strip()
    if not raw:
        livingsupport = SCRIPT_DIR / "token_livingsupport.json"
        legacy = os.environ.get("GMAIL_LEGACY_MULTI_ACCOUNTS", "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        if livingsupport.exists() and not legacy:
            return [livingsupport]

        # 215 共通の複数アカウント運用（存在するものだけを採用）
        default_multi = []
        for name in (
            "token_livingsupport.json",
            "token_estate.json",
            "token_m19m.json",
            "token_chk59.json",
        ):
            p = SCRIPT_DIR / name
            if p.exists():
                default_multi.append(p)
        if len(default_multi) >= 2:
            return default_multi

        token2 = SCRIPT_DIR / "token2.json"
        if token_path.exists() and token2.exists():
            try:
                d1 = json.loads(token_path.read_text(encoding="utf-8"))
                d2 = json.loads(token2.read_text(encoding="utf-8"))
                if token_satisfies_215_scopes(d1) and token_satisfies_215_scopes(d2):
                    return [token_path, token2]
            except Exception:
                pass

        return [token_path]
    paths = []
    for part in raw.split(","):
        p = part.strip()
        if p:
            paths.append(Path(p))
    return paths or [token_path]


def resolve_sent_supplement_token_paths(primary_paths: list[Path]) -> list[Path]:
    """
    admin 単独取込時でも、estate / m19m から送信トレイの漏れを拾う。
    パートナー送信は estate 等から直接送ることが多いため。

    送信トレイの「読取」には gmail.send は不要。read/modify があれば拾う
   （send 欠落でブラウザ再同意を起こさない）。
    """
    primary_resolved = {p.resolve() for p in primary_paths if p.exists()}
    out: list[Path] = []
    for name in ("token_estate.json", "token_m19m.json", "token.json"):
        p = SCRIPT_DIR / name
        if not p.exists():
            continue
        try:
            rp = p.resolve()
        except Exception:
            rp = p
        if rp in primary_resolved:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if token_satisfies_read_modify_scopes(d):
                out.append(p)
        except Exception:
            continue
    return out


def build_service_for_token(
    token_path_for_account: Path,
    *,
    scopes: list[str] | None = None,
    open_browser: bool = True,
):
    """tokenファイルごとにGmailサービスを作成し、(service, emailAddress) を返す。

    scopes:
      - 省略時は送信込みの GMAIL_SCOPES_215（従来どおり）
      - 取込・LINE公式エクスポート等は GMAIL_SCOPES_READ_MODIFY を渡す
        （send 欠落の estate でもブラウザを開かない）
    open_browser:
      - False なら不足時に再同意せず例外（非対話向け）
    """
    from gmail_api_scopes import granted_scopes_from_token_record

    required = list(scopes) if scopes is not None else list(SCOPES)
    creds = None
    existing_record: dict | None = None
    if token_path_for_account.exists():
        token_data = json.loads(token_path_for_account.read_text(encoding="utf-8"))
        existing_record = dict(token_data)
        creds_data = dict(token_data)
        if "client_id" not in creds_data and credentials_path.exists():
            cred_data = json.loads(credentials_path.read_text(encoding="utf-8"))
            client = cred_data.get("installed") or cred_data.get("web", {})
            creds_data["client_id"] = client.get("client_id")
            creds_data["client_secret"] = client.get("client_secret")
            creds_data["token_uri"] = "https://oauth2.googleapis.com/token"
            if "access_token" in creds_data and "token" not in creds_data:
                creds_data["token"] = creds_data["access_token"]
        try:
            # token に記録されたスコープで Credentials を構築（余剰スコープは許容）。
            granted_list = sorted(granted_scopes_from_token_record(creds_data)) or required
            creds = Credentials.from_authorized_user_info(creds_data, granted_list)
            if creds and not token_satisfies_scopes(creds_data, required):
                creds = None
        except Exception:
            creds = None

    refreshed = False
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            refreshed = True
        except Exception:
            creds = None

    if not creds or not creds.valid:
        if not open_browser:
            raise RuntimeError(
                f"Gmail token 不足または失効: {token_path_for_account.name} "
                f"（必要スコープ: {', '.join(required)}）。ブラウザ再同意が必要です。"
            )
        # 既存に send 等があれば再同意でも落とさない（取込の狭い required だけだと消失する）。
        flow_scopes = resolve_scopes_for_oauth_flow(required, existing_record)
        # スコープ不足のとき毎回ブラウザ同意になる（estate が readonly 単独だと送信で頻発）。
        # 非対話・エージェント経由では先に明示メッセージを出し、ハングに見えないようにする。
        print(
            f"📎 Gmail 再同意が必要: {token_path_for_account.name}\n"
            f"   必要スコープ: {', '.join(flow_scopes)}\n"
            f"   ブラウザが開いたら対象アカウントで許可してください"
            f"（estate なら {personal_value('GMAIL_ESTATE_EMAIL')}）。\n"
            f"   一度フルスコープで同意すれば、以後は毎回聞かれません。",
            file=sys.stderr,
            flush=True,
        )
        flow = InstalledAppFlow.from_client_secrets_file(
            str(credentials_path), flow_scopes
        )
        # include_granted_scopes は Drive/Calendar 等の既存付与と混ざり
        # 「Scope has changed」で失敗しやすいので付けない（Gmail 専用 token を維持）。
        login_hint = os.environ.get("GMAIL_LOGIN_HINT", "").strip() or None
        # webbrowser がエージェント環境で失敗することがあるため URL を明示し
        # macOS の open でも開く。timeout で無限ハングを防ぐ。
        auth_kwargs = dict(access_type="offline", prompt="consent")
        if login_hint:
            auth_kwargs["login_hint"] = login_hint

        import webbrowser

        # run_local_server は webbrowser.get(...).open を使う（open 直呼びではない）
        _wb_get = webbrowser.get

        def _get_and_wrap(using=None):
            ctrl = _wb_get(using)
            _ctrl_open = ctrl.open

            def _open_and_echo(url, new=0, autoraise=True):
                print(f"   認可URL: {url}", file=sys.stderr, flush=True)
                if sys.platform == "darwin":
                    try:
                        subprocess.run(
                            ["open", url],
                            check=False,
                            capture_output=True,
                            timeout=10,
                        )
                    except Exception:
                        pass
                try:
                    return _ctrl_open(url, new=new, autoraise=autoraise)
                except Exception:
                    return False

            ctrl.open = _open_and_echo  # type: ignore[method-assign]
            return ctrl

        webbrowser.get = _get_and_wrap  # type: ignore[assignment]
        try:
            creds = flow.run_local_server(
                port=0,
                open_browser=True,
                timeout_seconds=300,
                **auth_kwargs,
            )
        finally:
            webbrowser.get = _wb_get  # type: ignore[assignment]
        refreshed = True

    if refreshed:
        # 既存 gmail.*（特に send）を JSON 上でも落とさない
        payload = merge_gmail_scopes_for_persist(
            creds.to_json(),
            existing_token_path=token_path_for_account,
            existing_record=existing_record,
        )
        save_token_json_and_sync(token_path_for_account, payload)
        if not getattr(creds, "refresh_token", None):
            print(
                f"警告: refresh_token が取得できていません: {token_path_for_account.name}",
                file=sys.stderr,
            )
        print(f"token を更新しました: {token_path_for_account.name}")
        sys.stdout.flush()

    service = build("gmail", "v1", credentials=creds)
    profile = service.users().getProfile(userId="me").execute()
    email_addr = profile.get("emailAddress", "")
    return service, email_addr




from yoritoori_utils import (
    YORITOORI_FILENAME,
    insert_after_timeline_heading,
    parse_received_date_folder,
    resolve_incoming_attach_date_dir,
    resolve_incoming_attach_dir,
)


def extract_email(from_header):
    if not from_header:
        return None
    m = re.search(r"<([^>]+)>", from_header)
    if m:
        return m.group(1).strip().lower()
    return from_header.strip().lower()


def extract_emails_from_header(to_header):
    """To/Cc ヘッダー文字列からメールアドレスを列挙。<> 内またはカンマ区切り。"""
    if not to_header or not to_header.strip():
        return []
    emails = []
    for part in re.split(r",", to_header):
        part = part.strip()
        m = re.search(r"<([^>]+)>", part)
        if m:
            emails.append(m.group(1).strip().lower())
        elif re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", part):
            emails.append(part.lower())
    return emails


def _normalize_domain(domain: str) -> str:
    return (domain or "").strip().lower().lstrip("@")


def _contact_yaml_mirror_paths(primary: Path) -> list[Path]:
    """学習時に更新する連絡先 YAML（正本＋存在すれば git-repos / OneDrive のミラー）。"""
    od = (
        Path.home()
        / "Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部"
        / "C2_ルーティン作業/26_パートナー社への相談/000_共通/連絡先一覧.yaml"
    )
    gr = Path.home() / "git-repos/215_kamiooya/C2_ルーティン作業/26_パートナー社への相談/000_共通/連絡先一覧.yaml"
    out: list[Path] = []
    seen: set[Path] = set()
    for p in (Path(primary), gr, od):
        try:
            rp = p.resolve()
        except OSError:
            continue
        if rp in seen or not rp.is_file():
            continue
        seen.add(rp)
        out.append(rp)
    return out


def _append_email_in_yaml_text(raw: str, folder: str, new_email: str) -> str | None:
    """
    指定 folder の emails: [...] 行にアドレスを追記した新テキストを返す。
    既にある／見つからない場合は None。
    """
    lines = raw.splitlines(keepends=True)
    folder_re = re.compile(rf'^(\s*)- folder:\s*["\']?{re.escape(folder)}["\']?\s*$')
    emails_re = re.compile(r'^(\s*emails:\s*)\[(.*)\](\s*(?:#.*)?)$')
    in_partner = False
    for i, line in enumerate(lines):
        if folder_re.match(line.rstrip("\n")):
            in_partner = True
            continue
        if in_partner and re.match(r"^\s*- folder:", line):
            break
        if not in_partner:
            continue
        m = emails_re.match(line.rstrip("\n"))
        if not m:
            continue
        prefix, inner, suffix = m.group(1), m.group(2).strip(), m.group(3) or ""
        existing = []
        if inner:
            for tok in re.findall(r'["\']([^"\']+)["\']', inner):
                existing.append(tok.strip().lower())
        if new_email in existing:
            return None
        if inner:
            new_inner = f'{inner}, "{new_email}"'
        else:
            new_inner = f'"{new_email}"'
        nl = "\n" if line.endswith("\n") else ""
        lines[i] = f"{prefix}[{new_inner}]{suffix}{nl}"
        return "".join(lines)
    return None


def learn_partner_email(contact_path: Path, partner: dict, from_email: str) -> bool:
    """
    From が partner.email_domains かつ emails 未登録なら YAML に追記（.bak 付き）。
    OneDrive / git-repos の両方にあれば両方更新。成功で True。
    """
    from_email = (from_email or "").strip().lower()
    if not from_email or "@" not in from_email:
        return False
    domains = {_normalize_domain(d) for d in (partner.get("email_domains") or []) if d}
    if not domains:
        return False
    if _normalize_domain(from_email.rsplit("@", 1)[-1]) not in domains:
        return False
    emails = [e.lower().strip() for e in (partner.get("emails") or [])]
    if from_email in emails:
        return False

    folder = partner.get("folder") or ""
    if not folder:
        return False

    stamp = datetime.now(JST).strftime("%Y%m%d_%H%M%S")
    learned_any = False
    for path in _contact_yaml_mirror_paths(contact_path):
        raw = path.read_text(encoding="utf-8")
        updated = _append_email_in_yaml_text(raw, folder, from_email)
        if updated is None:
            continue
        bak = path.with_name(f"{path.name}.bak.{stamp}")
        shutil.copy2(path, bak)
        path.write_text(updated, encoding="utf-8")
        print(f"  📎 emails 学習: {from_email} → {path.name}（bak: {bak.name}）")
        learned_any = True

    if learned_any:
        emails_list = partner.setdefault("emails", [])
        if from_email not in [e.lower().strip() for e in emails_list]:
            emails_list.append(from_email)
    return learned_any


class PartnerResolver:
    """連絡先一覧からの受信マッチ（email → domain → to_name_hints）。"""

    def __init__(self, partners, contact_path: Path, learn_emails: bool = True):
        self.partners = partners
        self.contact_path = Path(contact_path)
        self.learn_emails = learn_emails
        self.email_to_partner = {}
        self.domain_to_partner = {}
        self.hint_partners = []  # (hints_lower, partner)

        for p in partners:
            for e in p.get("emails") or []:
                key = e.lower().strip()
                if key:
                    self.email_to_partner[key] = p
            for d in p.get("email_domains") or []:
                nd = _normalize_domain(d)
                if nd and nd not in self.domain_to_partner:
                    self.domain_to_partner[nd] = p
            hints = [str(h).strip() for h in (p.get("to_name_hints") or []) if str(h).strip()]
            if hints:
                self.hint_partners.append(([h.lower() for h in hints], p))

    def has_match_config(self) -> bool:
        return bool(self.email_to_partner or self.domain_to_partner or self.hint_partners)

    def resolve(self, from_email, to_header="", cc_header="") -> tuple:
        """(partner, match_kind) 。不一致は (None, None)。kind: email|domain|to_hint"""
        email = (from_email or "").strip().lower()
        if email and email in self.email_to_partner:
            return self.email_to_partner[email], "email"
        if email and "@" in email:
            domain = _normalize_domain(email.rsplit("@", 1)[-1])
            if domain in self.domain_to_partner:
                return self.domain_to_partner[domain], "domain"
        blob = f"{to_header or ''} {cc_header or ''}".lower()
        if blob.strip():
            for hints, p in self.hint_partners:
                for h in hints:
                    if h in blob:
                        return p, "to_hint"
        return None, None

    def maybe_learn(self, partner, from_email: str) -> bool:
        if not self.learn_emails:
            return False
        learned = learn_partner_email(self.contact_path, partner, from_email)
        if learned and from_email:
            fe = from_email.strip().lower()
            self.email_to_partner[fe] = partner
        return learned

    def gmail_from_query_parts(self) -> list[str]:
        parts = [f"from:{e}" for e in self.email_to_partner]
        for d in self.domain_to_partner:
            parts.append(f"from:@{d}")
        return parts

    def gmail_to_query_parts(self) -> list[str]:
        parts = [f"to:{e}" for e in self.email_to_partner]
        for d in self.domain_to_partner:
            parts.append(f"to:@{d}")
        return parts


def parse_email_body(payload):
    """メール本文を取得。multipart のネスト構造も再帰的に探索。"""
    plain = ""
    html = ""

    def walk(p):
        nonlocal plain, html
        if not p:
            return
        if p.get("mimeType") == "text/plain" and p.get("body", {}).get("data"):
            try:
                plain = base64.urlsafe_b64decode(p["body"]["data"]).decode("utf-8")
            except Exception:
                pass
        elif p.get("mimeType") == "text/html" and p.get("body", {}).get("data"):
            try:
                raw = base64.urlsafe_b64decode(p["body"]["data"]).decode("utf-8")
                html = re.sub(r"<[^>]+>", "\n", raw)
                html = re.sub(r"\n+", "\n", html).strip()
            except Exception:
                pass
        else:
            for child in p.get("parts") or []:
                walk(child)

    if payload.get("body") and payload["body"].get("data"):
        try:
            plain = base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8")
        except Exception:
            pass
    for p in payload.get("parts") or []:
        walk(p)

    return (plain or html).strip()


def format_date(dt):
    """日本時間で表示。タイムゾーン付きの場合は JST に変換してからフォーマット（OSに依存しない）。"""
    if dt.tzinfo:
        dt = dt.astimezone(JST).replace(tzinfo=None)
    return dt.strftime("%Y/%m/%d %H:%M")


def collect_attachment_parts(payload):
    parts = []

    def walk(p):
        if not p:
            return
        if p.get("filename") and p.get("body", {}).get("attachmentId"):
            parts.append({"filename": p["filename"], "attachmentId": p["body"]["attachmentId"]})
        if p.get("parts"):
            for child in p["parts"]:
                walk(child)

    walk(payload)
    return parts


def collect_attachment_filenames(payload):
    """送信メールのペイロードから添付ファイル名のみを列挙（ダウンロードしない）。"""
    names = []

    def walk(p):
        if not p:
            return
        if p.get("filename"):
            names.append(p["filename"])
        if p.get("parts"):
            for child in p["parts"]:
                walk(child)

    walk(payload)
    return names


def sanitize_filename(name):
    s = re.sub(r'[<>:"/\\|?*]', "_", name)
    s = re.sub(r"\s+", "_", s)
    return s or "attachment"


def save_attachments(service, message_id, payload, folder_path, date_str):
    attachment_parts = collect_attachment_parts(payload)
    if not attachment_parts:
        return []

    attach_dir = resolve_incoming_attach_date_dir(base_path / folder_path, date_str)
    date_folder = parse_received_date_folder(date_str)

    date_prefix = date_str.replace("/", "").replace(" ", "_")
    saved = []

    for i, part in enumerate(attachment_parts):
        att = (
            service.users()
            .messages()
            .attachments()
            .get(userId="me", messageId=message_id, id=part["attachmentId"])
            .execute()
        )
        data = att.get("data", "")
        data = data.replace("-", "+").replace("_", "/")
        buf = base64.b64decode(data)

        safe = sanitize_filename(part["filename"])
        ext = os.path.splitext(safe)[1]
        base_name = os.path.splitext(safe)[0]

        if len(attachment_parts) > 1:
            dest_path = attach_dir / f"{date_prefix}_{base_name}_{i + 1}{ext}"
        else:
            dest_path = attach_dir / f"{date_prefix}_{safe}"

        counter = 0
        while dest_path.exists():
            counter += 1
            stem, ext = dest_path.stem, dest_path.suffix
            dest_path = attach_dir / f"{stem}_{counter}{ext}"

        dest_path.write_bytes(buf)
        saved.append(f"{date_folder}/{dest_path.name}")

    return saved


def parse_yoritoori_existing():
    """各やり取り.md から既存エントリの (partner_name, subject, date_yyyymmdd) を抽出。"""
    existing = set()
    for folder in base_path.iterdir():
        if not folder.is_dir():
            continue
        md_path = folder / YORITOORI_FILENAME
        if not md_path.exists():
            continue
        content = md_path.read_text(encoding="utf-8")
        blocks = re.split(r"\n---\s*\n", content)
        for block in blocks:
            m = re.search(
                r"### (\d{4}/\d{2}/\d{2})(?:\s+(\d{1,2}:\d{2}))?｜([^｜]+)｜相手から返信",
                block,
            )
            if not m:
                continue
            date_part = m.group(1)
            partner_name = (m.group(3) or "").strip()
            subject = ""
            sm = re.search(r"\*\*件名\*\*:\s*(.+)", block)
            if sm:
                subject = sm.group(1).strip()
            key = (partner_name, subject, date_part.replace("/", "-"))
            existing.add(key)
    return existing


def parse_yoritoori_existing_sent():
    """各やり取り.md から既存の「自分から送信」エントリの (partner_name, subject, date_yyyymmdd) を抽出。重複判定用。"""
    existing = set()
    for folder in base_path.iterdir():
        if not folder.is_dir():
            continue
        md_path = folder / YORITOORI_FILENAME
        if not md_path.exists():
            continue
        content = md_path.read_text(encoding="utf-8")
        blocks = re.split(r"\n---\s*\n", content)
        for block in blocks:
            m = re.search(
                r"### (\d{4}/\d{2}/\d{2})(?:\s+(\d{1,2}:\d{2}))?｜([^｜]+)｜自分から送信",
                block,
            )
            if not m:
                continue
            date_part = m.group(1).replace("/", "-")
            partner_name = (m.group(3) or "").strip()
            subject = ""
            sm = re.search(r"\*\*件名\*\*:\s*(.+)", block)
            if sm:
                subject = sm.group(1).strip()
            existing.add((partner_name, subject, date_part))
    return existing


def append_sent_to_yoritoori(folder_path, partner_name, date_str, subject, body, attachment_names=None):
    """やり取り.md に「自分から送信」ブロックを追記。送信トレイから取り込んだ用。"""
    from yoritoori_utils import make_summary

    if attachment_names is None:
        attachment_names = []

    md_path = base_path / folder_path / YORITOORI_FILENAME
    if not md_path.exists():
        print(f"{YORITOORI_FILENAME} が見つかりません: {md_path}", file=sys.stderr)
        return False

    summary = make_summary(body)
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
    md_path.write_text(insert_after_timeline_heading(content, block), encoding="utf-8")
    mirror_yoritoori_md_to_gitrepos(md_path)
    return True


def append_to_yoritoori(folder_path, partner_name, date_str, body, attachment_names=None, subject=""):
    if attachment_names is None:
        attachment_names = []

    from yoritoori_utils import make_summary, YORITOORI_FILENAME, resolve_incoming_attach_dir

    md_path = base_path / folder_path / YORITOORI_FILENAME
    if not md_path.exists():
        print(f"{YORITOORI_FILENAME} が見つかりません: {md_path}", file=sys.stderr)
        return False

    summary = make_summary(body)
    subject_block = ""
    if subject:
        subject_block = f"**件名**: {subject}\n"

    attach_block = ""
    if attachment_names:
        attach_block = "\n**添付ファイル**: " + ", ".join(attachment_names) + "（添付フォルダに保存）\n"

    content = md_path.read_text(encoding="utf-8")
    block = f"""

### {date_str}｜{partner_name}｜相手から返信｜{summary}

{subject_block}{body}{attach_block}

---
"""
    md_path.write_text(insert_after_timeline_heading(content, block), encoding="utf-8")
    mirror_yoritoori_md_to_gitrepos(md_path)
    return True


# 自分発信（BCC 控えを「相手から返信」にしない）。scripts/is_self_email と同値
_SELF_SENDER_KEYS = ("GMAIL_ESTATE_EMAIL", "GMAIL_ADMIN_EMAIL", "JARVIS_M19M_ADDRESS")
_KNOWN_SELF_SENDERS = {
    value.strip().lower()
    for key in _SELF_SENDER_KEYS
    if (value := personal_value(key))
}
# だれでも取れるドメインは「ドメインごと自分」とみなさない
_FREE_MAIL_DOMAINS = {"gmail.com", "googlemail.com", "icloud.com", "outlook.com", "yahoo.co.jp"}


def _self_domain() -> str:
    """自社ドメイン "@…"（GMAIL_ADMIN_EMAIL から）。未設定・フリーメールは空。"""
    domain = personal_value("GMAIL_ADMIN_EMAIL").strip().lower().rpartition("@")[2]
    return f"@{domain}" if domain and domain not in _FREE_MAIL_DOMAINS else ""


_SELF_DOMAIN = _self_domain()


def _require_self_senders() -> None:
    """自分のアドレスの変数が足りなければ止める（自分の送信控えを「相手から返信」と書かないため）。"""
    missing = [key for key in _SELF_SENDER_KEYS if not personal_value(key).strip()]
    if missing:
        print(
            f"エラー: 変数 {'、'.join(missing)} が未設定のため取込を止めます（.env.jarvis_private に設定）。",
            file=sys.stderr,
        )
        sys.exit(1)


def _is_self_sender(email: str | None, from_raw: str | None = None) -> bool:
    e = (email or "").strip().lower()
    if e in _KNOWN_SELF_SENDERS or (_SELF_DOMAIN and e.endswith(_SELF_DOMAIN)):
        return True
    raw = (from_raw or "").strip().lower()
    return any(s in raw for s in _KNOWN_SELF_SENDERS) or bool(_SELF_DOMAIN and _SELF_DOMAIN in raw)


def process_message(service, msg, resolver, mark_read=True):
    """1件のメールを処理し、やり取りに追記。追記したら True。"""
    full = service.users().messages().get(userId="me", id=msg["id"], format="full").execute()
    headers = full.get("payload", {}).get("headers", [])

    from_val = next((h["value"] for h in headers if h["name"].lower() == "from"), None)
    to_val = next((h["value"] for h in headers if h["name"].lower() == "to"), "")
    cc_val = next((h["value"] for h in headers if h["name"].lower() == "cc"), "")
    from_date = next((h["value"] for h in headers if h["name"].lower() == "date"), None)
    subject = next((h["value"] for h in headers if h["name"].lower() == "subject"), "")

    email = extract_email(from_val)
    if not email and not (to_val or cc_val):
        return False

    # estate 等の送信 BCC 控えは SENT（自分から送信）が正。to_hint で受信扱いにしない
    if _is_self_sender(email, from_val):
        return False

    partner, match_kind = resolver.resolve(email, to_header=to_val or "", cc_header=cc_val or "")
    if not partner:
        return False

    payload = full.get("payload", {})
    body = parse_email_body(payload)

    if from_date:
        try:
            dt = email_utils.parsedate_to_datetime(from_date)
            date_str = format_date(dt)
        except (TypeError, ValueError):
            date_str = format_date(datetime.now())
    else:
        date_str = format_date(datetime.now())

    attachment_names = []
    try:
        attachment_names = save_attachments(service, msg["id"], payload, partner["folder"], date_str)
    except Exception as e:
        print(f"添付の保存中にエラー: {e}", file=sys.stderr)

    ok = append_to_yoritoori(partner["folder"], partner["name"], date_str, body, attachment_names, subject)
    if ok:
        learned = resolver.maybe_learn(partner, email) if email else False
        log_msg = (
            f"追記: {partner['name']} ({email or '—'}) match={match_kind}"
            f" learned={'yes' if learned else 'no'} - {subject[:40]}..."
        )
        if attachment_names:
            log_msg += f" [添付{len(attachment_names)}件]"
        print(log_msg)
        if mark_read:
            service.users().messages().modify(
                userId="me",
                id=msg["id"],
                body={"removeLabelIds": ["UNREAD"]},
            ).execute()
        return True
    return False


def main():
    parser = argparse.ArgumentParser(description="Gmail のメールをやり取り.md に追記")
    parser.add_argument("--include-read", action="store_true", help="既読含む。やり取りの漏れを検出して追加（受信のみ）")
    parser.add_argument("--include-sent", action="store_true", help="送信トレイをやり取りに追記（自分から送信の漏れを追加）")
    parser.add_argument("--add-at", metavar="DATETIME", help='指定時刻のメールを追加。例: "2026-02-11 14:30"')
    parser.add_argument(
        "--import-from",
        metavar="EMAIL",
        help="指定差出人（from）の直近メールを一括取り込み（初回用途。既読/未読問わず）",
    )
    parser.add_argument("--days", type=int, default=30, help="--import-from の対象期間（日）。デフォルト30日")
    parser.add_argument(
        "--import-from-to-partner",
        metavar="PARTNER",
        help="指定差出人（from）の直近メールを、指定パートナーのフォルダへ強制取り込み（初回用途）",
    )
    parser.add_argument(
        "--no-learn-emails",
        action="store_true",
        help="email_domains で拾った新規 From を連絡先一覧.yaml へ追記しない",
    )
    args = parser.parse_args()
    _require_self_senders()

    if not credentials_path.exists():
        print("エラー: credentials.json が見つかりません", file=sys.stderr)
        print(f"配置場所: {credentials_path}", file=sys.stderr)
        print("Gmail_API_設定手順.md を参照してください。", file=sys.stderr)
        sys.exit(1)

    config = yaml.safe_load(contact_path.read_text(encoding="utf-8"))
    partners = config.get("partners", [])

    learn_env = os.environ.get("YORITOORI_LEARN_EMAILS", "1").strip().lower()
    learn_emails = (not args.no_learn_emails) and learn_env not in ("0", "false", "no", "off")
    resolver = PartnerResolver(partners, contact_path, learn_emails=learn_emails)

    if not resolver.has_match_config():
        print("警告: 連絡先一覧.yaml にメール照合設定がありません。", file=sys.stderr)
        print("emails / email_domains / to_name_hints を追加してください。", file=sys.stderr)
        sys.exit(1)

    token_paths = resolve_token_paths()
    existing = None
    existing_sent = None
    # 取込は読取中心。estate が readonly 単独でもブラウザ同意を開かない。
    # 非対話（launchd / エージェント）では不足時にハングさせず fail-fast。
    interactive = sys.stdin is not None and sys.stdin.isatty()

    def _import_service(tpath: Path):
        token_data = {}
        if tpath.is_file():
            try:
                token_data = json.loads(tpath.read_text(encoding="utf-8"))
            except Exception:
                token_data = {}
        scopes = resolve_read_scopes_for_token(token_data)
        return build_service_for_token(
            tpath, scopes=scopes, open_browser=interactive
        )

    for idx, tpath in enumerate(token_paths, start=1):
        try:
            service, account_email = _import_service(tpath)
        except RuntimeError as e:
            print(f"スキップ（認証）: {tpath.name}: {e}", file=sys.stderr)
            continue
        label = account_email or str(tpath)
        print(f"\n=== Gmailアカウント {idx}/{len(token_paths)}: {label} ===")
        sys.stdout.flush()

        if args.add_at:
            _run_add_at(service, resolver, args.add_at)
        elif args.import_from_to_partner:
            _run_import_from_to_partner(service, partners, args.import_from_to_partner, args.import_from, args.days)
        elif args.import_from:
            _run_import_from(service, resolver, args.import_from, args.days)
        elif args.include_read:
            _, existing = _run_include_read(service, resolver, existing=existing)
        elif args.include_sent:
            print("送信トレイを確認しています...")
            sys.stdout.flush()
            _, existing_sent = _run_include_sent(service, resolver, existing_sent=existing_sent)
        else:
            # 通常: 漏れ確認（既読含む）→ 未読処理 → 送信トレイの漏れ確認
            print("漏れメールを確認しています（既読含む）...")
            sys.stdout.flush()
            _, existing = _run_include_read(service, resolver, existing=existing)
            print()
            print("未読メールを確認しています...")
            sys.stdout.flush()
            _run_unread_only(service, resolver)
            print()
            print("送信トレイを確認しています...")
            sys.stdout.flush()
            _, existing_sent = _run_include_sent(service, resolver, existing_sent=existing_sent)

    supplement = resolve_sent_supplement_token_paths(token_paths)
    for tpath in supplement:
        try:
            service, account_email = _import_service(tpath)
        except RuntimeError as e:
            print(f"スキップ（認証・補完）: {tpath.name}: {e}", file=sys.stderr)
            continue
        label = account_email or str(tpath)
        print(f"\n=== Gmail送信トレイ補完: {label} ===")
        sys.stdout.flush()
        _, existing_sent = _run_include_sent(service, resolver, existing_sent=existing_sent)

    print("\n完了しました。")
    sys.stdout.flush()


def _run_unread_only(service, resolver):
    """未読メールを処理し、やり取りに追記して既読にする。"""
    result = service.users().messages().list(userId="me", q="is:unread", maxResults=50).execute()
    messages = result.get("messages", [])

    if not messages:
        print("未読メールはありません。")
        sys.stdout.flush()
        return 0

    appended = 0
    for msg in messages:
        if process_message(service, msg, resolver, mark_read=True):
            appended += 1

    if appended > 0:
        print(f"{appended} 件の返信をやり取りに追記し、既読にしました。")
    else:
        print("連絡先一覧に一致する未読メールはありませんでした。")
    sys.stdout.flush()
    return appended


def _run_include_read(service, resolver, existing=None):
    """既読含む。やり取りの漏れを検出して追加。"""
    if existing is None:
        existing = parse_yoritoori_existing()

    parts = resolver.gmail_from_query_parts()
    if not parts:
        print("直近30日にパートナーからのメールはありませんでした。（from 照合設定なし）")
        sys.stdout.flush()
        return 0, existing

    from_query = " OR ".join(parts)
    query = f"({from_query}) newer_than:30d"
    result = service.users().messages().list(userId="me", q=query, maxResults=100).execute()
    messages = result.get("messages", [])

    if not messages:
        print("直近30日にパートナーからのメールはありませんでした。")
        sys.stdout.flush()
        return 0, existing

    appended = 0
    for msg in messages:
        full = service.users().messages().get(userId="me", id=msg["id"], format="full").execute()
        headers = full.get("payload", {}).get("headers", [])
        from_val = next((h["value"] for h in headers if h["name"].lower() == "from"), None)
        to_val = next((h["value"] for h in headers if h["name"].lower() == "to"), "")
        cc_val = next((h["value"] for h in headers if h["name"].lower() == "cc"), "")
        from_date = next((h["value"] for h in headers if h["name"].lower() == "date"), None)
        subject = next((h["value"] for h in headers if h["name"].lower() == "subject"), "")

        email = extract_email(from_val)
        partner, _kind = resolver.resolve(email, to_header=to_val or "", cc_header=cc_val or "")
        if not partner:
            continue

        if from_date:
            try:
                dt = email_utils.parsedate_to_datetime(from_date)
                date_str = format_date(dt)
            except (TypeError, ValueError):
                date_str = format_date(datetime.now())
        else:
            date_str = format_date(datetime.now())

        date_key = date_str[:10].replace("/", "-")
        key = (partner["name"], subject.strip(), date_key)
        if key in existing:
            continue

        if process_message(service, msg, resolver, mark_read=False):
            appended += 1
            existing.add(key)

    if appended > 0:
        print(f"{appended} 件の漏れメールをやり取りに追記しました。")
    else:
        print("やり取りに漏れているメールはありませんでした。")
    sys.stdout.flush()
    return appended, existing


def _run_include_sent(service, resolver, existing_sent=None):
    """送信トレイ（SENT）からパートナーあてのメールを取得し、やり取りに「自分から送信」として追記。"""
    if existing_sent is None:
        existing_sent = parse_yoritoori_existing_sent()
    parts = resolver.gmail_to_query_parts()
    if not parts:
        print("送信トレイにパートナーあてのメールはありませんでした。（to 照合設定なし）")
        sys.stdout.flush()
        return 0, existing_sent
    to_query = " OR ".join(parts)
    query = f"in:sent ({to_query}) newer_than:30d"
    result = service.users().messages().list(userId="me", q=query, maxResults=100).execute()
    messages = result.get("messages", [])

    if not messages:
        print("直近30日にパートナーあての送信メールはありませんでした。")
        sys.stdout.flush()
        return 0, existing_sent

    appended = 0
    for msg in messages:
        full = service.users().messages().get(userId="me", id=msg["id"], format="full").execute()
        headers = full.get("payload", {}).get("headers", [])
        to_val = next((h["value"] for h in headers if h["name"].lower() == "to"), None)
        from_date = next((h["value"] for h in headers if h["name"].lower() == "date"), None)
        subject = next((h["value"] for h in headers if h["name"].lower() == "subject"), "")

        to_emails = extract_emails_from_header(to_val)
        partner = None
        for e in to_emails:
            p, _kind = resolver.resolve(e)
            if p:
                partner = p
                break
            # ドメインのみ一致も resolve で拾える（From 扱いだがアドレス文字列は同じ）
        if not partner and to_val:
            # To 表示名ヒント（LEAF 等）
            p, kind = resolver.resolve("", to_header=to_val or "", cc_header="")
            if p and kind == "to_hint":
                partner = p
        if not partner:
            continue

        payload = full.get("payload", {})
        body = parse_email_body(payload)
        attachment_names = collect_attachment_filenames(payload)

        if from_date:
            try:
                dt = email_utils.parsedate_to_datetime(from_date)
                date_str = format_date(dt)
            except (TypeError, ValueError):
                date_str = format_date(datetime.now())
        else:
            date_str = format_date(datetime.now())

        date_key = date_str[:10].replace("/", "-")
        key = (partner["name"], subject.strip(), date_key)
        if key in existing_sent:
            continue

        if append_sent_to_yoritoori(partner["folder"], partner["name"], date_str, subject.strip(), body, attachment_names):
            appended += 1
            existing_sent.add(key)
            print(f"追記（送信）: {partner['name']} - {subject[:50]}...")

    if appended > 0:
        print(f"{appended} 件の送信メールをやり取りに追記しました。")
    else:
        print("やり取りに漏れている送信メールはありませんでした。")
    sys.stdout.flush()
    return appended, existing_sent


def _run_add_at(service, resolver, add_at_str):
    """指定時刻（日本時間）±30分 のメールを追加。日付・比較はすべて JST で行う。"""
    try:
        target_dt = datetime.strptime(add_at_str.strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        try:
            target_dt = datetime.strptime(add_at_str.strip(), "%H:%M")
            now = datetime.now()
            target_dt = target_dt.replace(year=now.year, month=now.month, day=now.day)
        except ValueError:
            print(
                f"エラー: 時刻形式が不正です。YYYY-MM-DD HH:MM または HH:MM を指定してください: {add_at_str}",
                file=sys.stderr,
            )
            sys.exit(1)

    start_dt = target_dt - timedelta(minutes=30)
    end_dt = target_dt + timedelta(minutes=30)

    # 指定時刻は日本時間として解釈。Gmail の after/before は PST 等で解釈されるため、前後1日広めに取得してから日本時間でフィルタする
    parts = resolver.gmail_from_query_parts()
    if not parts:
        print("エラー: from 照合設定がありません。", file=sys.stderr)
        sys.exit(1)
    from_query = " OR ".join(parts)
    after_date = (target_dt - timedelta(days=1)).strftime("%Y/%m/%d")
    before_date = (target_dt + timedelta(days=2)).strftime("%Y/%m/%d")
    query = f"({from_query}) after:{after_date} before:{before_date}"
    result = service.users().messages().list(userId="me", q=query, maxResults=50).execute()
    messages = result.get("messages", [])
    existing = parse_yoritoori_existing()
    appended = 0

    for msg in messages:
        full = service.users().messages().get(userId="me", id=msg["id"], format="full").execute()
        headers = full.get("payload", {}).get("headers", [])
        from_date = next((h["value"] for h in headers if h["name"].lower() == "date"), None)
        subject = next((h["value"] for h in headers if h["name"].lower() == "subject"), "")
        if from_date:
            try:
                dt = email_utils.parsedate_to_datetime(from_date)
                if dt.tzinfo:
                    dt = dt.astimezone(JST).replace(tzinfo=None)
            except (TypeError, ValueError):
                dt = datetime.now(JST).replace(tzinfo=None)
        else:
            dt = datetime.now(JST).replace(tzinfo=None)

        # 比較は日本時間の時刻で（target_dt は「日本時間」として指定された時刻）
        if not (start_dt <= dt <= end_dt):
            continue

        date_str = format_date(dt)
        date_key = date_str[:10].replace("/", "-")
        if (subject.strip(), date_key) in existing:
            continue

        if process_message(service, msg, resolver, mark_read=False):
            appended += 1
            existing.add((subject.strip(), date_key))

    if appended > 0:
        print(f"\n{appended} 件のメールをやり取りに追記しました。")
    else:
        print(f"{add_at_str} 前後30分に該当するメールは見つかりませんでした。")


def _run_import_from(service, resolver, from_email, days):
    """指定 from の直近days日分を全件取り込み（初回用途）。"""
    from_email = (from_email or "").strip().lower()
    if not from_email:
        print("エラー: --import-from の EMAIL が空です。", file=sys.stderr)
        sys.exit(1)
    partner, _kind = resolver.resolve(from_email)
    if not partner:
        print(
            f"エラー: {from_email} が 連絡先一覧.yaml に照合できません。"
            "（emails または email_domains に追加してから実行してください）",
            file=sys.stderr,
        )
        sys.exit(1)

    query = f"from:{from_email} newer_than:{int(days)}d"
    result = service.users().messages().list(userId="me", q=query, maxResults=500).execute()
    messages = result.get("messages", [])
    if not messages:
        print(f"直近{days}日に {from_email} からのメールはありませんでした。")
        sys.stdout.flush()
        return 0

    existing = parse_yoritoori_existing()
    appended = 0

    for msg in messages:
        full = service.users().messages().get(userId="me", id=msg["id"], format="full").execute()
        headers = full.get("payload", {}).get("headers", [])
        from_date = next((h["value"] for h in headers if h["name"].lower() == "date"), None)
        subject = next((h["value"] for h in headers if h["name"].lower() == "subject"), "")

        if from_date:
            try:
                dt = email_utils.parsedate_to_datetime(from_date)
                date_str = format_date(dt)
            except (TypeError, ValueError):
                date_str = format_date(datetime.now())
        else:
            date_str = format_date(datetime.now())

        date_key = date_str[:10].replace("/", "-")
        key = (partner["name"], subject.strip(), date_key)
        if key in existing:
            continue

        if process_message(service, msg, resolver, mark_read=False):
            appended += 1
            existing.add(key)

    if appended > 0:
        print(f"{partner['name']}：{appended} 件のメールをやり取りに追記しました。（直近{days}日／from:{from_email}）")
    else:
        print(f"{partner['name']}：追記対象はありませんでした。（直近{days}日／from:{from_email}）")
    sys.stdout.flush()
    return appended


def _run_import_from_to_partner(service, partners, partner_name_or_folder, from_email, days):
    """
    指定 from の直近days日分を、指定パートナーのフォルダへ強制取り込みする。
    - 例: 自分のGmailから「転送/共有」されたパートナー関連メールを、初回だけまとめて取り込む用途
    """
    from_email = (from_email or "").strip().lower()
    if not from_email:
        print("エラー: --import-from-to-partner 使用時は --import-from EMAIL も指定してください。", file=sys.stderr)
        sys.exit(1)

    partner_name_or_folder = (partner_name_or_folder or "").strip()
    partner = None
    for p in partners:
        if p.get("name") == partner_name_or_folder or p.get("folder") == partner_name_or_folder:
            partner = p
            break
    if not partner:
        print(f"エラー: パートナー '{partner_name_or_folder}' が見つかりません。", file=sys.stderr)
        sys.exit(1)

    query = f"from:{from_email} newer_than:{int(days)}d"
    result = service.users().messages().list(userId="me", q=query, maxResults=500).execute()
    messages = result.get("messages", [])
    if not messages:
        print(f"直近{days}日に {from_email} からのメールはありませんでした。")
        sys.stdout.flush()
        return 0

    # 指定パートナーのフォルダだけを対象に既存判定（他パートナーと混ざらないように）
    md_path = base_path / partner["folder"] / YORITOORI_FILENAME
    if md_path.exists():
        content = md_path.read_text(encoding="utf-8")
    else:
        content = ""

    existing = set()
    blocks = re.split(r"\n---\s*\n", content)
    for block in blocks:
        m = re.search(r"### (\d{4}/\d{2}/\d{2}).*｜[^｜]+｜相手から返信", block)
        if not m:
            continue
        date_part = m.group(1).replace("/", "-")
        subject = ""
        sm = re.search(r"\*\*件名\*\*:\s*(.+)", block)
        if sm:
            subject = sm.group(1).strip()
        existing.add((subject, date_part))

    appended = 0
    for msg in messages:
        full = service.users().messages().get(userId="me", id=msg["id"], format="full").execute()
        headers = full.get("payload", {}).get("headers", [])
        from_date = next((h["value"] for h in headers if h["name"].lower() == "date"), None)
        subject = next((h["value"] for h in headers if h["name"].lower() == "subject"), "")

        if from_date:
            try:
                dt = email_utils.parsedate_to_datetime(from_date)
                date_str = format_date(dt)
            except (TypeError, ValueError):
                date_str = format_date(datetime.now())
        else:
            date_str = format_date(datetime.now())

        date_key = date_str[:10].replace("/", "-")
        key = (subject.strip(), date_key)
        if key in existing:
            continue

        payload = full.get("payload", {})
        body = parse_email_body(payload)

        attachment_names = []
        try:
            attachment_names = save_attachments(service, msg["id"], payload, partner["folder"], date_str)
        except Exception as e:
            print(f"添付の保存中にエラー: {e}", file=sys.stderr)

        if append_to_yoritoori(partner["folder"], partner["name"], date_str, body, attachment_names, subject.strip()):
            appended += 1
            existing.add(key)
            log_msg = f"追記: {partner['name']} (from:{from_email}) - {subject[:40]}..."
            if attachment_names:
                log_msg += f" [添付{len(attachment_names)}件]"
            print(log_msg)

    if appended > 0:
        print(f"{partner['name']}：{appended} 件をやり取りに追記しました。（直近{days}日／from:{from_email}）")
    else:
        print(f"{partner['name']}：追記対象はありませんでした。（直近{days}日／from:{from_email}）")
    sys.stdout.flush()
    return appended


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(e, file=sys.stderr)
        sys.exit(1)
