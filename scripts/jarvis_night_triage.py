#!/usr/bin/env python3
"""
Jarvis: 夜間メールトリアージ（パートナー + admin Gmail 全般）

1. gmail_to_yoritoori.py で取込（パートナー・任意）
2. 5.やり取り.md / admin INBOX から未返信候補を抽出
3. 既定はヒューリスティックで未返信インボックス化（Gemini/Cursor 判定・下書きなし）
   （パートナー: Gmail ＋ Chatwork／LINE／iMessage。815 オプチャは下書きしない）
4. 815神大家オプチャの直近更新概要を queue に載せる（kind=activity）
5. Gmail 既読（取込時点）＋ .jarvis_state/night_triage/queue.json 更新

使い方:
  python scripts/jarvis_night_triage.py --dry-run
  python scripts/jarvis_night_triage.py --skip-fetch --lane all
  python scripts/jarvis_night_triage.py --lane general --skip-fetch --limit 5
  python scripts/jarvis_night_triage.py --apply-draft 12
  python scripts/jarvis_night_triage.py --send-gmail 12   # general のみ・承認後
  # LLM（定額AI・Mac）: --allow-llm --engine gemini  ※ 2026-12-13 から engine=gemini は jarvis_flat_ai（従量の Gemini は呼ばない）
  python scripts/jarvis_night_triage.py --dry-run --skip-fetch --no-gui   # 画面なしで中身だけ確かめる

目的: パートナーと admin Gmail の未返信を拾い、本人が朝に見るキュー（ダッシュボード）へ並べる。
起動: Mac の launchd（夜間）から。手動は上の「使い方」。

設定（環境変数が先、無ければ .env.jarvis_private。名前の見本は config/personal.example.env・値はリポに書かない）:
  OWNER_NAME / PERSONAL_NAME / COMPANY_NAME  判定・下書きプロンプトの本人名・署名、チャットの「自分の発言」判定
  JARVIS_SELF_SPEAKER_NAMES                   「自分」とみなす発言者名（カンマ区切り。無ければ上の3つから作る）
  YORITOORI_BASE_PATH                         パートナー相談フォルダ（5.やり取り.md の置き場）
  JARVIS_ONEDRIVE_ROOT                        OneDrive の根（無ければ ~/Library/CloudStorage/OneDrive-個人用）
  JARVIS_PYTHON_MAC                           取込スクリプトを動かす Python（無ければ ~/selenium_env/venv/bin/python）
  JARVIS_NIGHT_TRIAGE_LOG_DIR                 実行ログ（無ければ ~/Library/Logs/jarvis_night_triage）
  JARVIS_TRIAGE_DASHBOARD_LABEL               ローカル画面の launchd ラベル（任意）
  JARVIS_NIGHT_TRIAGE_NO_GUI=1                通知・ブラウザ起動をしない（--no-gui と同じ）
  PARTNER_CONTACTS_PRIVATE_JSON ほか          既存の設定（apps/jarvis-dashboard/config/partner_contacts.private.example.json）

出力: .jarvis_state/night_triage/queue.json（キュー）、同 config.json（任意の動作設定）、
  ログは JARVIS_NIGHT_TRIAGE_LOG_DIR。--dry-run は取込・既読化・キュー保存・送信をしない。

画面なし: このスクリプトは Selenium・ブラウザ操作を使わない（取込の gmail_to_yoritoori.py も Gmail API）。
  画面に頼るのは macOS の通知（osascript）とダッシュボードを開く open／launchctl だけで、
  --no-gui か Mac 以外では自動で飛ばす。Keychain は読まないのでロック解除も要らない。
  ただし --allow-llm の定額AI（jarvis_flat_ai）・cursor-agent は各 CLI のログイン状態に依存する（Mac 専用）。
"""
from __future__ import annotations

from jarvis_mail_full_text import body_metadata

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jarvis_chat_ack import has_ask, is_ack_only, is_file_only
from jarvis_cloud_file import read_text_cloud
from jarvis_mail_human import is_navi_approval_notice
from jarvis_thread_context import compact_context

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
STATE_DIR = REPO / ".jarvis_state" / "night_triage"


def run_mail_action_slack(ma: Path) -> subprocess.CompletedProcess:
    """T3（116 の #consult 投稿）。同時起動の直列化は ma 側が持つ（ここではロックしない）。

    timeout は ma 側のロック待ち（120秒）＋投稿の時間より長くする。
    """
    return subprocess.run(
        [sys.executable, str(ma), "--from-triage", "--limit", "5"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=300,
    )


QUEUE_PATH = STATE_DIR / "queue.json"
CONFIG_PATH = STATE_DIR / "config.json"
MANUAL_DIR = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"

# Graph 相対パス（jarvis_onedrive_graph / GHA 共用）
PARTNER_BASE_REL = (
    "215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談"
)


def _setting(key: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む（jarvis_personal_config と同じ読み方）。"""
    try:
        from jarvis_personal_config import personal_value  # noqa: PLC0415

        return (personal_value(key) or "").strip()
    except Exception:  # noqa: BLE001 — 読めない時は環境変数だけ
        return (os.environ.get(key) or "").strip()


def _path_setting(key: str, default: Path) -> Path:
    v = _setting(key)
    return Path(v).expanduser() if v else default


# 決め打ちのパスは設定（環境変数／.env.jarvis_private）で差し替えられる。無ければ従来の置き場。
LOG_DIR = _path_setting("JARVIS_NIGHT_TRIAGE_LOG_DIR", Path.home() / "Library" / "Logs" / "jarvis_night_triage")
PY = _path_setting("JARVIS_PYTHON_MAC", Path.home() / "selenium_env" / "venv" / "bin" / "python")
ONEDRIVE_ROOT = _path_setting("JARVIS_ONEDRIVE_ROOT", Path.home() / "Library" / "CloudStorage" / "OneDrive-個人用")
ONEDRIVE_PARTNER = ONEDRIVE_ROOT / PARTNER_BASE_REL

HEADING_RE = re.compile(
    r"^###\s+(\d{4}/\d{2}/\d{2}(?:\s+\d{2}:\d{2})?)\s*｜\s*([^｜]+)\s*｜\s*([^｜]+)\s*｜\s*(.*)$"
)
SUBJECT_RE = re.compile(r"^\*\*件名\*\*\s*[:：]\s*(.+)$", re.MULTILINE)
RE_PREFIX_RE = re.compile(r"^((re|fw|fwd|返信|転送)\s*[:：]\s*)+", re.I)

# 自動スキップ（要返信判定を呼ばない）
NOISE_SUBJECT_RE = re.compile(
    r"(password|パスワード|MailGates|mgc-filelink|配信漏れ|"
    r"アーカイブ動画|プレゼントのご案内|\[toall\]|"
    # 神大家AIナビの登録完了の自動通知（返事も判断も要らない。「承認をお願いします」は is_navi_approval_notice が見る）
    r"AIナビ】\s*ご登録完了のお知らせ)",
    re.I,
)
NOISE_BODY_RE = re.compile(
    r"(添付リンクのパスワード|以下のURLをクリックすることにより|"
    r"This is password notification|添付ファイルダウンロードページへ遷移)",
    re.I,
)
# MailGates ラッパ本文の後に実本文が続くことがある → ノイズ判定前に除去
MAILGATES_PREAMBLE_RE = re.compile(
    r"(?:以下のURLをクリックすることにより[\s\S]*?(?:Password Needed|添付ファイル数|Number of attachment)[^\n]*\n*)+"
    r"|(?:Hello,\s*the attachment can be downloaded[\s\S]*?(?:Password Needed|Number of attachment)[^\n]*\n*)+",
    re.I,
)
# 件名末尾の「（会社名 担当者名）」等。返信側に無いと同一スレが未返信扱いになる
SUBJECT_SUFFIX_PAREN_RE = re.compile(r"[\s　]*[（(][^）)]{1,40}[）)]\s*$")

SKIP_FOLDERS = {
    "000_共通",
    "815_神大家オプチャ",
    "P815_神大家オプチャ",
    "809_神大家運営回答",  # 一斉配信中心・返信義務なし
    "P809_神大家運営回答",
}

OPENCHAT_ROOT_NAME = "P815_神大家オプチャ"
PLACEHOLDER_BODY_RE = re.compile(r"(\[本文なし|E2EE|復号でき|プレースホルダ)", re.I)
# Chatwork システム通知・スタンプのみ等（要返信判定対象外）
CHAT_NOISE_RE = re.compile(
    r"(\[dtext:|chatroom_member|chatroom_added|chatroom_chat_edited|chatroom_chatna|"
    r"\[deleted\]|入室しました|退室しました|"
    r"^\[?(画像|スタンプ|動画|ファイル|ボイスメッセージ)\]?$)",
    re.I,
)
ACTIVITY_LOOKBACK_DEFAULT = 7
ACTIVITY_PER_PARTNER = 3
ACTIVITY_PARTNER_MAX = 30
ACTIVITY_OPENCHAT_MAX = 40

DEFAULT_GEMINI_MODEL = "gemini-flash-lite-latest"
DEFAULT_ENGINE = "gemini"


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def partner_base() -> Path:
    env = (os.environ.get("YORITOORI_BASE_PATH") or "").strip()
    if env:
        p = Path(env).expanduser()
        if p.is_dir():
            return p.resolve()
    if ONEDRIVE_PARTNER.is_dir():
        return ONEDRIVE_PARTNER.resolve()
    return (REPO / "215_kamiooya" / "C2_ルーティン作業" / "26_パートナー社への相談").resolve()


def load_dotenv_private() -> None:
    env_path = REPO / ".env.jarvis_private"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip().strip("'").strip('"')
        if k and k not in os.environ:
            os.environ[k] = v


def load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_config() -> dict[str, Any]:
    cfg = load_json(
        CONFIG_PATH,
        {
            "engine": DEFAULT_ENGINE,
            "gemini_model": DEFAULT_GEMINI_MODEL,
            "disabled": False,
            "max_drafts_per_run": 15,
            "lookback_days": 90,
        },
    )
    return cfg


def normalize_subject(subject: str) -> str:
    s = (subject or "").strip()
    s = RE_PREFIX_RE.sub("", s).strip()
    # [Password] だけの差はスレキーから外す（パスワード通知自体は NOISE_SUBJECT で除外）
    s = re.sub(r"^\[Password\]\s*", "", s, flags=re.I).strip()
    # 末尾の送信者・会社サフィックスを複数段はぎ取る
    for _ in range(3):
        nxt = SUBJECT_SUFFIX_PAREN_RE.sub("", s).strip()
        if nxt == s:
            break
        s = nxt
    s = re.sub(r"\s+", " ", s)
    return s


def substantive_body(body: str) -> str:
    """MailGates ラッパを除いた本文。空ならパスワード／リンク案内のみとみなす。"""
    text = (body or "").strip()
    if not text:
        return ""
    text = MAILGATES_PREAMBLE_RE.sub("", text).strip()
    # URL 行・有効期限行だけ残るケース
    lines = []
    for line in text.splitlines():
        ln = line.strip()
        if not ln:
            continue
        if re.search(r"mgc-filelink\.cybermail\.jp|有効期限\s*\(Expiry", ln, re.I):
            continue
        if re.match(r"^https?://\S+$", ln):
            continue
        if re.match(r"^※?パスワードが必要", ln):
            continue
        lines.append(ln)
    return "\n".join(lines).strip()


def is_noise_mail(subject: str, body: str, summary: str = "") -> bool:
    """パスワード通知・MailGatesのみはノイズ。ラッパ＋実本文はノイズにしない。"""
    if NOISE_SUBJECT_RE.search(subject or "") or is_navi_approval_notice(subject or ""):
        return True
    sub = substantive_body(body or "")
    if not sub:
        # ラッパ除去後が空 → 純ノイズ（または要約だけがノイズ）
        if NOISE_BODY_RE.search(body or "") or NOISE_BODY_RE.search(summary or ""):
            return True
        return False
    # 実本文があるときは本文ノイズ正規では落とさない（件名ノイズは上で判定済）
    return False


def is_gmail_channel(channel: str) -> bool:
    ch = (channel or "").strip()
    if ch in ("相手から返信", "自分から送信"):
        return True
    # Gmail 明示付き（将来拡張）
    if "Gmail" in ch and ("相手から返信" in ch or "自分から送信" in ch):
        if any(x in ch for x in ("Chatwork", "LINE", "SMS", "iMessage", "オープンチャット")):
            return False
        return True
    return False


def is_inbound(channel: str) -> bool:
    return "相手から返信" in (channel or "") and "自分から送信" not in (channel or "")


def chat_channel_kind(channel: str) -> str | None:
    """Chatwork / LINE / iMessage ならラベル、メール等なら None。"""
    ch = channel or ""
    if "Chatwork" in ch:
        return "Chatwork"
    if "iMessage" in ch or "/SMS" in ch or "（SMS" in ch or "SMS/" in ch:
        return "iMessage"
    if "LINE" in ch or "CHRLINE" in ch or "公式エクスポート" in ch:
        return "LINE"
    return None


def is_chat_inbound(channel: str) -> bool:
    ch = channel or ""
    if "自分から送信" in ch:
        return False
    if "相手から返信" in ch:
        return True
    # LINE グループ見出し: …（…受信）
    if "受信" in ch and "送信" not in ch:
        return True
    if "公式エクスポート" in ch:
        return True
    return False


# LINE グループの書き出し行: "2026/10/28 20:12  山田太郎  本文"
_CHAT_SPEAKER_LINE_RE = re.compile(
    r"^\s*\d{4}/\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2}\s+(.+?)\s{2,}\S"
)
_CORP_AFFIX_RE = re.compile(r"株式会社|有限会社|合同会社|一般社団法人|（株）|\(株\)")


def owner_name() -> str:
    """呼び名（姓など）。OWNER_NAME。未設定なら「オーナー」。"""
    return _setting("OWNER_NAME") or "オーナー"


def owner_full_name() -> str:
    """氏名。PERSONAL_NAME。未設定なら呼び名。"""
    return _setting("PERSONAL_NAME") or owner_name()


def company_name() -> str:
    return _setting("COMPANY_NAME")


def self_speaker_names() -> list[str]:
    """チャットで「自分」とみなす発言者名。

    JARVIS_SELF_SPEAKER_NAMES（カンマ区切り）があればそれ。無ければ
    OWNER_NAME・PERSONAL_NAME・COMPANY_NAME（法人格の語は外す）から作る。
    """
    explicit = _setting("JARVIS_SELF_SPEAKER_NAMES")
    if explicit:
        raw = [x for x in re.split(r"[,、]", explicit)]
    else:
        raw = [_setting("OWNER_NAME"), _setting("PERSONAL_NAME"), _CORP_AFFIX_RE.sub("", company_name())]
    out: list[str] = []
    for n in raw:
        n = re.sub(r"\s+", "", n or "")
        if n and n not in out:
            out.append(n)
    return out


def build_self_speaker_re(names: list[str]) -> re.Pattern[str] | None:
    """名前の文字の間の空白は許す（「山田 太郎」も「山田太郎」も当てる）。"""
    parts = [r"\s*".join(re.escape(ch) for ch in n) for n in names if n]
    return re.compile("|".join(parts)) if parts else None


_SELF_SPEAKER_RE_CACHE: list[re.Pattern[str] | None] = []


def _self_speaker_re() -> re.Pattern[str] | None:
    if not _SELF_SPEAKER_RE_CACHE:
        _SELF_SPEAKER_RE_CACHE.append(build_self_speaker_re(self_speaker_names()))
    return _SELF_SPEAKER_RE_CACHE[0]


def reset_settings_cache() -> None:
    """テスト用: 設定を読み直す。"""
    global _PARTNER_EMAILS
    _SELF_SPEAKER_RE_CACHE.clear()
    _PARTNER_EMAILS = None


def chat_last_speaker_is_self(body: str) -> bool:
    """見出しは「受信」でも、本文の最後の発言者が自分なら返信不要。

    LINE グループはブロックごとに「（…受信）」見出しで書き出され、自分の発言も混ざる。
    最後の発言者が本人なら未返信候補にしない（2026-10-29: 自分の発言が pending に出ていた）。
    本人の名前は self_speaker_names()（設定から読む）。設定が無ければ常に False。
    """
    last = ""
    for line in str(body or "").splitlines():
        m = _CHAT_SPEAKER_LINE_RE.match(line)
        if m:
            last = m.group(1).strip()
    pat = _self_speaker_re()
    return bool(last and pat and pat.search(last))


def chat_entry_time(e: dict[str, Any]) -> str:
    """発言の時刻。LINE の書き出しは見出しが日付だけなので、本文の発言行の時刻で補う。"""
    at = str(e.get("received_at") or "").strip()
    if len(at) >= 16:
        return at
    last = ""
    for line in str(e.get("body") or "").splitlines():
        if _CHAT_SPEAKER_LINE_RE.match(line):
            m = re.match(r"\s*(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})", line)
            if m:
                y, mo, d, h, mi = m.groups()
                last = f"{y}/{int(mo):02d}/{int(d):02d} {int(h):02d}:{mi}"
    return last if last[:10] == at[:10] and last else at


def order_chat_entries(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """古い順に並べる。同じ時刻なら、ファイル（新しい順）で後ろにある方を古いとみなす。

    日付だけで並べると、同じ日の一番古い発言が「最後の発言」になり、返信済みの会話が
    未返信に残っていた（2026-12-30・アイテム589）。
    """
    return [e for _i, e in sorted(enumerate(items), key=lambda x: (chat_entry_time(x[1]), -x[0]))]


def find_replied_chat_pending(
    rows: list[dict[str, Any]], entries: list[dict[str, Any]]
) -> list[tuple[dict[str, Any], datetime]]:
    """LINE／iMessage の pending のうち、その発言より後に同じ会話で自分が発言している行と、その時刻。

    行そのものが自分の発言だった時も含む。元の発言が記録の中に見つからない行・「迷った」行は触らない。
    Chatwork とメールは GHA 側（jarvis_gha_partner_triage.find_replied_pending）が見る。
    """

    def norm(body: Any) -> str:
        return "".join(str(body or "").split())

    threads: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        ch = e.get("channel") or ""
        kind = chat_channel_kind(ch)
        if kind in ("LINE", "iMessage"):
            threads.setdefault(chat_thread_key(e.get("folder") or "", ch, kind), []).append(e)

    def is_self(e: dict[str, Any]) -> bool:
        return "自分から送信" in (e.get("channel") or "") or chat_last_speaker_is_self(e.get("body") or "")

    ordered = [order_chat_entries(v) for v in threads.values()]
    out: list[tuple[dict[str, Any], datetime]] = []
    for row in rows:
        body = norm(row.get("original_body"))
        if not body or (row.get("payload") or {}).get("loopware_hesitated_at"):
            continue
        hits = [
            (items, i)
            for items in ordered
            for i, e in enumerate(items)
            if e.get("folder") == row.get("folder")
            and str(e.get("received_at") or "") == str(row.get("received_at") or "")
            and norm(e.get("body")) == body
        ]
        if len(hits) != 1:  # 見つからない・どの会話か決められない
            continue
        items, i = hits[0]
        mine = next((e for e in items[i:] if is_self(e)), None)
        at = parse_received_at(chat_entry_time(mine)) if mine else None
        if at:
            out.append((row, at))
    return out


def close_replied_chat_pending(entries: list[dict[str, Any]]) -> int:
    """返信済みの LINE／iMessage の pending を done にする。閉じた件数を返す。"""
    from jarvis_gha_partner_triage import _readonly_client, close_replied_pending

    sb = _readonly_client()
    if sb is None:
        return 0
    r = (
        sb.table("triage_items")
        .select("id,folder,received_at,original_body,payload")
        .eq("lane", "partner")
        .eq("status", "pending")
        .in_("channel", ["LINE", "iMessage"])
        .limit(500)
        .execute()
    )
    return close_replied_pending(sb, find_replied_chat_pending(r.data or [], entries))


def is_chat_noise(summary: str, body: str, subject: str = "") -> bool:
    blob = f"{summary or ''}\n{subject or ''}\n{(body or '')[:500]}"
    if CHAT_NOISE_RE.search(blob):
        return True
    if PLACEHOLDER_BODY_RE.search(summary or "") and PLACEHOLDER_BODY_RE.search(body or ""):
        return True
    text = re.sub(r"\s+", "", (summary or "") + (body or "")[:200])
    if not text or text in ("（要約なし）", "（本文未取得）"):
        return True
    return False


def chat_thread_key(folder: str, channel: str, kind: str) -> str:
    """folder|kind|room。Chatwork はルーム名をキーに含める。"""
    ch = channel or ""
    room = ""
    m = re.search(r"Chatwork[・･\s]*([^）)\]]+)", ch)
    if m:
        room = m.group(1).strip()
    elif kind == "LINE":
        m2 = re.search(r"（([^）]*LINE[^）]*)）", ch)
        if m2:
            room = m2.group(1).strip()
    return f"{folder}|{kind}|{room}"


def chat_entry_id(folder: str, received_at: str, kind: str, summary: str) -> str:
    raw = f"chat|{folder}|{kind}|{received_at}|{(summary or '')[:80]}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def parse_received_at(s: str) -> datetime | None:
    s = (s or "").strip()
    for fmt, n in (("%Y/%m/%d %H:%M", 16), ("%Y/%m/%d", 10)):
        try:
            return datetime.strptime(s[:n], fmt).replace(tzinfo=JST)
        except ValueError:
            continue
    return None


def activity_id(lane: str, folder: str, received_at: str, channel: str, summary: str) -> str:
    raw = f"{lane}|{folder}|{received_at}|{channel}|{(summary or '')[:80]}"
    return "a" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:11]


def summarize_activity_text(summary: str, body: str) -> str:
    text = (summary or "").strip() or (body or "").strip().replace("\n", " ")
    text = re.sub(r"\s+", " ", text).strip()
    if PLACEHOLDER_BODY_RE.search(text) or PLACEHOLDER_BODY_RE.search(body or ""):
        base = text[:120] if text and not PLACEHOLDER_BODY_RE.search(text[:40]) else ""
        return (base + " （本文未取得）").strip() if base else "（本文未取得）"
    return text[:180] if text else "（要約なし）"


def find_recent_chat_activity(
    entries: list[dict[str, Any]],
    lookback_days: int,
    *,
    per_partner: int = ACTIVITY_PER_PARTNER,
) -> list[dict[str, Any]]:
    """旧: パートナー Chatwork/LINE/iMessage の概要のみ。

    2026-09-12 以降は find_unreplied_chat → 要返信判定＋下書きへ昇格したため、
    二重表示を避け空リストを返す（815 オプチャ activity は別関数のまま）。
    """
    _ = (entries, lookback_days, per_partner)
    return []


def list_openchat_mds(base: Path) -> list[tuple[str, Path]]:
    root = base / OPENCHAT_ROOT_NAME
    out: list[tuple[str, Path]] = []
    if not root.is_dir():
        return out
    for p in sorted(root.iterdir()):
        if not p.is_dir() or p.name.startswith(".") or p.name.startswith("000_"):
            continue
        md = p / "5.やり取り.md"
        if md.is_file():
            out.append((p.name, md))
    return out


def parse_openchat_md(md_path: Path, group_folder: str) -> list[dict[str, Any]]:
    """815 オプチャの見出しをパース（欄数が可変）。"""
    text = md_path.read_text(encoding="utf-8", errors="replace")
    entries: list[dict[str, Any]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.startswith("### "):
            i += 1
            continue
        parts = [p.strip() for p in line[4:].split("｜")]
        if len(parts) < 5:
            i += 1
            continue
        received_at = parts[0]
        stream = parts[1] if len(parts) > 1 else ""
        group = parts[2] if len(parts) > 2 else group_folder
        # スレッドタイトル有無で位置がずれる
        direction = ""
        sender = ""
        summary = ""
        if len(parts) >= 6 and parts[3] in ("受信", "送信"):
            direction, sender, summary = parts[3], parts[4], "｜".join(parts[5:])
        elif len(parts) >= 7 and parts[4] in ("受信", "送信"):
            direction, sender, summary = parts[4], parts[5], "｜".join(parts[6:])
        else:
            # 末尾付近から 受信/送信 を探す
            for j, p in enumerate(parts):
                if p in ("受信", "送信"):
                    direction = p
                    sender = parts[j + 1] if j + 1 < len(parts) else ""
                    summary = "｜".join(parts[j + 2 :]) if j + 2 < len(parts) else ""
                    break
        body_lines: list[str] = []
        i += 1
        while i < len(lines) and not lines[i].startswith("### "):
            body_lines.append(lines[i])
            i += 1
        body = "\n".join(body_lines).strip()
        entries.append(
            {
                "folder": group_folder,
                "partner_name": group or group_folder,
                "received_at": received_at,
                "stream": stream,
                "direction": direction,
                "sender": sender,
                "summary": (summary or "")[:200],
                "body": body[:4000],
                "inbound": direction == "受信",
            }
        )
    return entries


def find_recent_openchat_activity(
    entries: list[dict[str, Any]],
    lookback_days: int,
) -> list[dict[str, Any]]:
    cutoff = None
    if lookback_days > 0:
        from datetime import timedelta

        cutoff = datetime.now(JST) - timedelta(days=lookback_days)
    picked: list[dict[str, Any]] = []
    ordered = sorted(entries, key=lambda x: x.get("received_at") or "", reverse=True)
    for e in ordered:
        if not e.get("inbound"):
            continue
        if cutoff:
            dt = parse_received_at(e.get("received_at") or "")
            if dt and dt < cutoff:
                continue
        summary = summarize_activity_text(e.get("summary") or "", e.get("body") or "")
        stream = e.get("stream") or "【メイン】"
        sender = e.get("sender") or ""
        subject = f"{stream} {sender}".strip()
        ch_label = stream.replace("【", "").replace("】", "") or "オープンチャット"
        folder = e.get("folder") or ""
        picked.append(
            {
                "id": activity_id(
                    "openchat",
                    folder,
                    e.get("received_at") or "",
                    f"{stream}|{sender}",
                    summary,
                ),
                "lane": "openchat",
                "kind": "activity",
                "status": "info",
                "channel": ch_label,
                "partner_name": e.get("partner_name") or folder,
                "folder": folder,
                "received_at": e.get("received_at") or "",
                "subject": subject[:120],
                "summary": summary,
                "body": (e.get("body") or "")[:2000],
                "priority": "",
                "draft_text": "",
            }
        )
    return picked


def replace_activity_items(queue: dict[str, Any], activities: list[dict[str, Any]]) -> int:
    """kind=activity を一括差し替え。同一 id は後勝ち（upsert 21000 防止）。"""
    kept = [it for it in queue.get("items") or [] if it.get("kind") != "activity"]
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for a in activities:
        iid = str(a.get("id") or "").strip()
        if not iid:
            continue
        item = queue_item_fields(
            {
                "id": iid,
                "lane": a.get("lane") or "partner",
                "partner_name": a.get("partner_name") or "",
                "folder": a.get("folder") or "",
                "subject": a.get("subject") or "",
                "received_at": a.get("received_at") or "",
                "body": a.get("body") or "",
            },
            {
                "kind": "activity",
                "status": "info",
                "channel": a.get("channel") or "",
                "summary": a.get("summary") or "",
                "priority": "",
                "draft_text": "",
                "reason": "",
            },
        )
        if iid not in by_id:
            order.append(iid)
        by_id[iid] = item
    stamped = [by_id[i] for i in order]
    # kept 側も id 重複があれば後勝ちで潰す
    kept_by: dict[str, dict[str, Any]] = {}
    kept_order: list[str] = []
    for it in kept:
        kid = str(it.get("id") or "").strip()
        if not kid:
            continue
        if kid not in kept_by:
            kept_order.append(kid)
        kept_by[kid] = it
    queue["items"] = [kept_by[i] for i in kept_order] + stamped
    queue["updated_at"] = now_iso()
    return len(stamped)


def entry_id(folder: str, received_at: str, subject: str) -> str:
    raw = f"{folder}|{received_at}|{normalize_subject(subject)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def parse_yoritoori(md_path: Path, partner_folder: str, partner_name: str) -> list[dict[str, Any]]:
    # OneDrive 未ダウンロードで EDEADLK のとき、1 社のために夜間トリアージ全体を落とさない
    text = read_text_cloud(md_path)
    if text is None:
        return []
    return parse_yoritoori_text(text, partner_folder, partner_name)


def parse_yoritoori_text(text: str, partner_folder: str, partner_name: str) -> list[dict[str, Any]]:
    lines = text.splitlines()
    entries: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        m = HEADING_RE.match(lines[i])
        if not m:
            i += 1
            continue
        received_at, name, channel, summary = m.group(1), m.group(2).strip(), m.group(3).strip(), m.group(4).strip()
        body_lines: list[str] = []
        i += 1
        while i < len(lines) and not HEADING_RE.match(lines[i]):
            body_lines.append(lines[i])
            i += 1
        body = "\n".join(body_lines).strip()
        sm = SUBJECT_RE.search(body)
        subject = (sm.group(1).strip() if sm else summary) or "(件名なし)"
        # 件名行以降の本文（引用込み・原文保存用は切らない）
        body_main = body
        if sm:
            body_main = body[sm.end() :].strip()
        entries.append(
            {
                "folder": partner_folder,
                "partner_name": name or partner_name,
                "received_at": received_at,
                "channel": channel,
                "summary": summary[:200],
                "subject": subject,
                "subject_norm": normalize_subject(subject),
                "body": body_main,
                "inbound": is_inbound(channel),
                "gmail": is_gmail_channel(channel),
            }
        )
    return entries


def find_unreplied(entries: list[dict[str, Any]], lookback_days: int) -> list[dict[str, Any]]:
    """同一 subject_norm の時系列で、最後が受信のものを未返信候補にする。"""
    gmail = [
        e
        for e in entries
        if e["gmail"]
        and not is_noise_mail(e.get("subject") or "", e.get("body") or "", e.get("summary") or "")
    ]
    # ファイルは新しい順 → スレッド内では古い順に並べ替えて判定
    by_subj: dict[str, list[dict[str, Any]]] = {}
    for e in gmail:
        by_subj.setdefault(e["subject_norm"] or e["summary"][:80], []).append(e)

    cutoff = None
    if lookback_days > 0:
        from datetime import timedelta

        cutoff = datetime.now(JST) - timedelta(days=lookback_days)

    candidates: list[dict[str, Any]] = []
    for _subj, items in by_subj.items():
        # received_at 昇順
        def _key(x: dict[str, Any]) -> str:
            return x["received_at"]

        ordered = sorted(items, key=_key)
        last = ordered[-1]
        if not last["inbound"]:
            continue
        # BCC 誤ラベル: 同時刻に「自分から送信」がある受信は未返信にしない
        ts = (last.get("received_at") or "")[:16]
        if ts and any(
            (not x.get("inbound")) and (x.get("received_at") or "")[:16] == ts
            for x in ordered
        ):
            continue
        # 自分発信本文が「相手から返信」として残っている場合も除外
        try:
            from jarvis_kurashift_re_inquiry_channel import (  # type: ignore
                looks_like_self_outbound_body,
            )

            if looks_like_self_outbound_body(last.get("body") or ""):
                continue
        except Exception:
            pass
        if cutoff:
            try:
                dt = datetime.strptime(last["received_at"][:16], "%Y/%m/%d %H:%M").replace(tzinfo=JST)
            except ValueError:
                try:
                    dt = datetime.strptime(last["received_at"][:10], "%Y/%m/%d").replace(tzinfo=JST)
                except ValueError:
                    dt = None
            if dt and dt < cutoff:
                continue
        # 文脈: 直近最大4通
        ctx = ordered[-4:]
        candidates.append(
            {
                **last,
                "lane": "partner",
                "channel": "Gmail",
                "channel_raw": last.get("channel") or "",
                "context": ctx,
                "id": entry_id(last["folder"], last["received_at"], last["subject"]),
            }
        )
    # 新しい順
    candidates.sort(key=lambda x: x["received_at"], reverse=True)
    return candidates


def pick_unreplied_index(ordered: list[dict[str, Any]]) -> int | None:
    """古い順の会話から、要返信の候補にする発言の位置。無ければ None。

    - 最後が自分の発言なら None。
    - 最後の相手の発言が「お礼・了承だけ」「ファイルだけ」なら、すぐ前に続けて送られた相手の発言
      （前日まで）に質問・依頼があるかを見て、あればそれを候補にする（質問を落とさないため）。
    - 残りがファイルだけなら最後のファイル（赤にはせず参考の件数に残す。jarvis_mail_ops_signal）、
      お礼・了承だけなら None。
    """
    if not ordered or not ordered[-1].get("inbound"):
        return None
    self_re = _self_speaker_re()
    last_at = parse_received_at(str(ordered[-1].get("received_at") or ""))
    file_at: int | None = None
    for i in range(len(ordered) - 1, -1, -1):
        e = ordered[i]
        if not e.get("inbound"):
            break
        at = parse_received_at(str(e.get("received_at") or ""))
        if last_at and at and (last_at.date() - at.date()).days > 1:
            break
        body = str(e.get("body") or "")
        if is_file_only(body, self_re):
            file_at = i if file_at is None else file_at
        elif is_ack_only(body, self_re):
            continue
        elif i == len(ordered) - 1 or has_ask(body, self_re):
            return i
        else:  # すぐ前の話に質問・依頼が無い。雑談を越えてさらに古い問いかけまでは戻らない
            break
    return file_at


def find_unreplied_chat(entries: list[dict[str, Any]], lookback_days: int) -> list[dict[str, Any]]:
    """Chatwork／LINE／iMessage: folder|kind|room 単位で、最後が受信のものを未返信候補にする。

    お礼・了承だけの発言は候補にしない（pick_unreplied_index）。
    """
    from datetime import timedelta

    by_key: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        ch_raw = e.get("channel") or ""
        kind = chat_channel_kind(ch_raw)
        if not kind:
            continue
        if is_chat_noise(e.get("summary") or "", e.get("body") or "", e.get("subject") or ""):
            continue
        if NOISE_SUBJECT_RE.search(e.get("summary") or "") or NOISE_SUBJECT_RE.search(e.get("subject") or ""):
            continue
        inbound = is_chat_inbound(ch_raw) and not chat_last_speaker_is_self(e.get("body") or "")
        folder = e.get("folder") or ""
        key = chat_thread_key(folder, ch_raw, kind)
        row = {
            **e,
            "inbound": inbound,
            "chat_kind": kind,
            "channel_raw": ch_raw,
        }
        by_key.setdefault(key, []).append(row)

    cutoff = None
    if lookback_days > 0:
        cutoff = datetime.now(JST) - timedelta(days=lookback_days)

    candidates: list[dict[str, Any]] = []
    for _key, items in by_key.items():
        ordered = order_chat_entries(items)
        idx = pick_unreplied_index(ordered)
        if idx is None:
            continue
        ordered = ordered[: idx + 1]
        last = ordered[-1]
        if cutoff:
            dt = parse_received_at(last.get("received_at") or "")
            if dt and dt < cutoff:
                continue
        kind = last.get("chat_kind") or "LINE"
        summary = summarize_activity_text(last.get("summary") or "", last.get("body") or "")
        subject = last.get("subject") or summary
        if not last.get("subject") or subject == last.get("summary"):
            subject = f"[{kind}] {summary[:100]}"
        ctx = ordered[-4:]
        candidates.append(
            {
                **last,
                "lane": "partner",
                "channel": kind,
                "subject": subject[:160],
                "summary": summary,
                "context": ctx,
                "id": chat_entry_id(
                    last.get("folder") or "",
                    last.get("received_at") or "",
                    kind,
                    summary,
                ),
            }
        )
    candidates.sort(key=lambda x: x.get("received_at") or "", reverse=True)
    return candidates


def list_partner_mds(base: Path) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    if not base.is_dir():
        return out
    for p in sorted(base.iterdir()):
        if not p.is_dir() or p.name.startswith(".") or p.name in SKIP_FOLDERS:
            continue
        if p.name.startswith(("815_", "P815_")):
            continue
        md = p / "5.やり取り.md"
        if md.is_file():
            out.append((p.name, md))
    return out


def run_gmail_fetch(dry_run: bool) -> int:
    script = MANUAL_DIR / "gmail_to_yoritoori.py"
    if not script.is_file():
        print(f"# fetch: script missing: {script}", file=sys.stderr)
        return 1
    if dry_run:
        print(f"# dry-run: would run {script}")
        return 0
    env = os.environ.copy()
    env.setdefault("YORITOORI_BASE_PATH", str(partner_base()))
    cmd = [str(PY), str(script)]
    print(f"# fetch: {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=str(MANUAL_DIR), env=env)
    return r.returncode


def gemini_generate(prompt: str, model: str, api_key: str) -> str:
    """互換の名前。2026-12-13 から従量課金の Gemini API は呼ばず、Mac の定額 AI（jarvis_flat_ai）で作る。

    model・api_key は受けるだけで使わない（59_ 従量課金ゼロ）。
    """
    del model, api_key
    import jarvis_flat_ai as flat  # noqa: PLC0415

    return flat.generate(prompt).text


def find_cursor_agent() -> str | None:
    for name in ("agent", "cursor-agent"):
        p = shutil.which(name)
        if p:
            return p
    local = Path.home() / ".local" / "bin"
    for name in ("agent", "cursor-agent"):
        p = local / name
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


def cursor_generate(prompt: str) -> str:
    exe = find_cursor_agent()
    if not exe:
        raise RuntimeError("cursor-agent / agent が見つかりません（未インストール）")
    # 非対話・読取専用（下書き生成のみ。ファイル書込させない）
    # --trust: launchd / Worker は対話プロンプト不可。未指定だと Workspace Trust で失敗する
    cmd = [
        exe,
        "-p",
        "--trust",
        "--workspace",
        str(REPO),
        "--mode",
        "ask",
        "--output-format",
        "text",
        prompt,
    ]
    r = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError(f"cursor-agent failed ({r.returncode}): {r.stderr[:500] or r.stdout[:500]}")
    return (r.stdout or "").strip()


def build_judge_prompt(c: dict[str, Any]) -> str:
    channel = (c.get("channel") or "Gmail").strip() or "Gmail"
    media = {
        "Gmail": "メール",
        "Chatwork": "Chatwork",
        "LINE": "LINE",
        "iMessage": "iMessage/SMS",
    }.get(channel, channel)
    ctx_lines = []
    for e in c.get("context") or []:
        role = "相手" if e.get("inbound") else "自分"
        subj = e.get("subject") or e.get("summary") or ""
        ctx_lines.append(f"[{e.get('received_at')}|{role}] {subj}\n{(e.get('body') or '')[:1200]}")
    return f"""あなたは不動産オーナー（{owner_name()}）の秘書です。{media} のやり取りについて返信が必要か判定してください。

相手: {c['partner_name']}（{c.get('folder') or c.get('from_email') or c.get('lane') or ''}）
チャネル: {media}
最新件名／要約: {c.get('subject') or ''}
最新受信: {c['received_at']}

直近のやり取り:
---
{chr(10).join(ctx_lines)}
---

次の JSON のみを返してください（Markdown不可）:
{{"needs_reply": true/false, "priority": "high"|"medium"|"low", "summary": "1行要約", "reason": "短い理由"}}

返信不要の例: 単なる承知の連絡、自動通知、パスワード通知、既に完結している御礼のみ、配信メール、広告、システム入退室、スタンプのみ。
返信要の例: 質問・依頼・署名依頼・確認待ち・期限あり・意思決定が必要。
"""


def draft_rule_lines(c: dict[str, Any]) -> list[tuple[str, str]]:
    """211 のルール帳（learned_rules.md）の言い回しルールのうち、この相手に当たるもの"""
    try:
        from jarvis_learned_rules import load_rulebook, rewrite_lines

        row = {
            "partner": c.get("partner_name") or c.get("partner") or "",
            "from_email": c.get("from_email") or "",
            "subject": c.get("subject") or "",
            "lane": c.get("lane") or "partner",
            "channel": c.get("channel") or "",
        }
        return rewrite_lines(load_rulebook("211"), row)
    except Exception as e:  # noqa: BLE001 — 下書きは止めない
        print(f"  # learned_rules 211 skip: {e}", file=sys.stderr)
        return []


def build_draft_prompt(
    c: dict[str, Any], judge: dict[str, Any], rules: list[tuple[str, str]] | None = None
) -> str:
    channel = (c.get("channel") or "Gmail").strip() or "Gmail"
    media = {
        "Gmail": "メール",
        "Chatwork": "Chatwork",
        "LINE": "LINE",
        "iMessage": "iMessage/SMS",
    }.get(channel, channel)
    ctx_lines = []
    for e in c.get("context") or []:
        role = "相手" if e.get("inbound") else "自分"
        ctx_lines.append(f"[{e.get('received_at')}|{role}]\n{(e.get('body') or '')[:1500]}")
    line_hint = ""
    if channel == "LINE":
        line_hint = "- LINE 向け: 短め（目安200〜400字）。絵文字は相手のトーンに合わせ最小限。\n"
    # 本人が採用した言い回し（211 ルール帳。最大10行）
    learned = "".join(f"- {text}\n" for _rid, text in (rules or [])[:10])
    corp = company_name()
    who = f"{corp}の代表・{owner_full_name()}" if corp else owner_full_name()
    return f"""あなたは{who}です。パートナーへの返信（{media}）下書きを書いてください。

ルール:
- 日本語。丁寧だが冗長にしない。
- 冒頭は相手の呼び方に合わせる（〇〇様）。不明なら「ご担当者様」。
- 末尾署名は「{owner_name()}」のみ（会社名の長い署名ブロックは付けない）。
- 勝手な約束・金額・日付を捏造しない。文脈にないことは書かない。不明点は確認の一文にする。
- 件名行は書かない。本文のみ。
- 「Re:」や引用は付けない。
{line_hint}{learned}
パートナー: {c['partner_name']}
チャネル: {media}
件名（参考）: {c.get('subject') or ''}
判定要約: {judge.get('summary', '')}

直近やり取り:
---
{chr(10).join(ctx_lines)}
---

返信本文のみを出力してください。
"""


def extract_json_obj(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            raise
        return json.loads(m.group(0))


def generate_with_engine(engine: str, prompt: str, model: str, api_key: str) -> str:
    if engine == "gemini":
        # 名前は互換のまま。中身は定額 AI（従量の鍵は読まない）
        return gemini_generate(prompt, model, api_key)
    if engine == "cursor":
        return cursor_generate(prompt)
    raise RuntimeError(f"unknown engine: {engine}")


def gui_available() -> bool:
    """画面（通知・ブラウザ起動）を使えるか。

    JARVIS_NIGHT_TRIAGE_NO_GUI=1（または --no-gui）なら使わない。Mac 以外・osascript 無しも使わない。
    """
    if (os.environ.get("JARVIS_NIGHT_TRIAGE_NO_GUI") or "").strip().lower() in ("1", "true", "yes", "on"):
        return False
    return sys.platform == "darwin" and shutil.which("osascript") is not None


def macos_notify(title: str, body: str) -> None:
    if not gui_available():
        print(f"# notify (no-gui): {title}: {body}")
        return
    script = f'display notification {json.dumps(body)} with title {json.dumps(title)}'
    try:
        subprocess.run(["osascript", "-e", script], check=False, capture_output=True)
    except Exception:
        pass


LOCAL_DASHBOARD_URL = "http://127.0.0.1:8765/"
LAST_AUTO_OPEN_PATH = STATE_DIR / "last_auto_open_date"
# launchd のラベル（JARVIS_TRIAGE_DASHBOARD_LABEL で差し替え。無ければ従来の名前）
DASHBOARD_LABEL = _setting("JARVIS_TRIAGE_DASHBOARD_LABEL") or "com.matsunoma.jarvis.triage-dashboard"


def resolve_dashboard_url() -> str:
    """本番 Vercel URL（JARVIS_DASHBOARD_URL）があれば優先。なければローカル 8765。"""
    cloud = (os.environ.get("JARVIS_DASHBOARD_URL") or "").strip().rstrip("/")
    if cloud:
        return cloud + "/"
    return LOCAL_DASHBOARD_URL


# 後方互換
DASHBOARD_URL = LOCAL_DASHBOARD_URL


def pending_items(queue: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    q = queue if queue is not None else load_queue()
    return [it for it in (q.get("items") or []) if it.get("status") == "pending"]


def pending_partner_hint(items: list[dict[str, Any]], *, limit: int = 3) -> str:
    names: list[str] = []
    seen: set[str] = set()
    for it in items:
        name = str(it.get("partner") or it.get("folder") or it.get("from_email") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        names.append(name)
        if len(names) >= limit:
            break
    return "・".join(names)


def today_jst() -> str:
    return datetime.now(JST).strftime("%Y-%m-%d")


def already_auto_opened_today() -> bool:
    if not LAST_AUTO_OPEN_PATH.is_file():
        return False
    try:
        return LAST_AUTO_OPEN_PATH.read_text(encoding="utf-8").strip() == today_jst()
    except OSError:
        return False


def mark_auto_opened_today() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    LAST_AUTO_OPEN_PATH.write_text(today_jst() + "\n", encoding="utf-8")


def wait_dashboard_ready(*, timeout_s: float = 25.0) -> bool:
    """localhost:8765 が応答するまで待つ。必要なら launchd kickstart。"""
    deadline = time.time() + timeout_s
    kicked = False
    while time.time() < deadline:
        try:
            urllib.request.urlopen(DASHBOARD_URL, timeout=2)
            return True
        except Exception:
            if not kicked and time.time() + 10 < deadline:
                try:
                    uid = os.getuid()
                    subprocess.run(
                        ["launchctl", "kickstart", "-k", f"gui/{uid}/{DASHBOARD_LABEL}"],
                        capture_output=True,
                        timeout=10,
                    )
                except Exception:
                    pass
                kicked = True
            time.sleep(1.0)
    return False


def morning_open_require_pending() -> bool:
    """True なら pending≥1 のときだけ開く。既定は毎日開く（習慣化フェーズ）。

    軌道に乗ったら `.env.jarvis_private` に
    `JARVIS_MORNING_OPEN_REQUIRE_PENDING=1` を付ける。
    """
    return (os.environ.get("JARVIS_MORNING_OPEN_REQUIRE_PENDING") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def open_dashboard_browser(
    *,
    force: bool = False,
    dry_run: bool = False,
    require_daytime: bool = True,
) -> tuple[bool, str]:
    """
    ダッシュボードをブラウザで開く（1日1回）。
    既定: pending がなくても開く。
    JARVIS_MORNING_OPEN_REQUIRE_PENDING=1 のときだけ pending≥1 必須。
    force=False なら同一日の再オープンをスキップ。
    require_daytime=True なら 5:00–22:59 のみ（夜間の無人オープン防止）。
    戻り値: (opened_or_would_open, message)
    """
    items = pending_items()
    n = len(items)
    require_pending = morning_open_require_pending()
    if require_pending and n < 1:
        return False, "pending=0（オープン不要・REQUIRE_PENDING）"
    if not force and already_auto_opened_today():
        return False, f"pending={n} だが本日は既に自動オープン済み"
    hour = datetime.now(JST).hour
    if require_daytime and not (5 <= hour <= 22):
        return False, f"pending={n} だが表示時間外（hour={hour}）"
    url = resolve_dashboard_url()
    mode = "require_pending" if require_pending else "always"
    if dry_run:
        return True, f"dry-run: open する ({url}) mode={mode} pending={n}"
    if not gui_available():
        return False, f"画面なし（no-gui）のため open しない pending={n} url={url}"
    # ローカル 8765 のときだけ起動待ち。クラウドは常に到達可想定。
    if url.startswith("http://127.0.0.1") or url.startswith("http://localhost"):
        if not wait_dashboard_ready():
            return False, "ダッシュボード未応答（8765）"
    try:
        subprocess.run(["open", url], check=False, capture_output=True)
    except Exception as e:
        return False, f"open 失敗: {e}"
    mark_auto_opened_today()
    return True, f"opened pending={n} mode={mode} url={url}"


def load_queue() -> dict[str, Any]:
    data = load_json(QUEUE_PATH, {"version": 1, "items": [], "updated_at": None})
    if "items" not in data:
        data["items"] = []
    changed = False
    for it in data["items"]:
        if not it.get("lane"):
            it["lane"] = "partner"
            changed = True
    # 同一 id の二重行を除去（dashboard upsert の Postgres 21000 防止）
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for it in data["items"]:
        iid = str(it.get("id") or "").strip()
        if not iid:
            changed = True
            continue
        if iid not in by_id:
            order.append(iid)
        else:
            changed = True
        by_id[iid] = it
    if len(order) != len(data["items"]):
        data["items"] = [by_id[i] for i in order]
        changed = True
    if expire_stale_pending(data["items"]):
        changed = True
    if changed:
        data["updated_at"] = now_iso()
        save_json(QUEUE_PATH, data)
    return data


def expire_stale_pending(items: list[dict[str, Any]], *, now: datetime | None = None) -> int:
    """受信から N 日（既定 21）を過ぎた pending を skipped（auto_expired）に落とす。

    下書き生成は LLM オフが既定で pending は自然に減らず、6〜7 月分まで残って 283 件に膨らみ
    「件数」が判断材料にならなくなっていた（2026-10-24）。0 で無効。
    """
    days = int(os.environ.get("JARVIS_TRIAGE_PENDING_EXPIRE_DAYS") or "21")
    # 流し読み（skim）は 7 日で「見た」にする（2026-11-13 本人判断・#ops の赤をゴミで立てない）
    skim_days = int(os.environ.get("JARVIS_TRIAGE_SKIM_EXPIRE_DAYS") or "7")
    if days <= 0:
        return 0
    base = now or datetime.now(JST)
    n = 0
    for it in items:
        if it.get("status") != "pending":
            continue
        raw = str(it.get("received_at") or "").strip()
        try:
            rec = datetime.strptime(raw[:16], "%Y/%m/%d %H:%M").replace(tzinfo=JST)
        except ValueError:
            continue
        lim = skim_days if it.get("kind") == "skim" and 0 < skim_days < days else days
        if rec < base - timedelta(days=lim):
            it["status"] = "skipped"
            it["skip_reason"] = f"auto_expired_{lim}d"
            it["updated_at"] = now_iso()
            n += 1
    return n


def load_partner_emails() -> dict[str, list[str]]:
    """folder → emails。実値は private 側（環境変数 or ignore 済み JSON）。公開ミラーに残っていれば足す。"""
    import unicodedata

    config = REPO / "apps/jarvis-dashboard/config"
    by_folder: dict[str, list[str]] = {}

    def add(folder: str, emails: list[str]) -> None:
        folder = unicodedata.normalize("NFC", str(folder or "").strip())
        cur = by_folder.setdefault(folder, [])
        for e in emails:
            e = str(e).strip()
            if folder and "@" in e and e not in cur:
                cur.append(e)

    private_text = os.environ.get("PARTNER_CONTACTS_PRIVATE_JSON", "").strip()
    private_file = config / "partner_contacts.private.json"
    if not private_text and private_file.is_file():
        try:
            private_text = private_file.read_text(encoding="utf-8")
        except Exception:
            private_text = ""
    if private_text:
        try:
            for k, v in (json.loads(private_text).get("emails_by_folder") or {}).items():
                if isinstance(v, list):
                    add(k, v)
        except Exception:
            pass
    mirror = config / "partner_contacts.json"
    if mirror.is_file():
        try:
            for p in json.loads(mirror.read_text(encoding="utf-8")).get("partners") or []:
                add(str(p.get("folder") or ""), list(p.get("emails") or []))
        except Exception:
            pass
    out: dict[str, list[str]] = {}
    for folder, emails in by_folder.items():
        if not folder or not emails:
            continue
        for key in (folder, unicodedata.normalize("NFC", folder), unicodedata.normalize("NFD", folder)):
            out[key] = emails
    return out


_PARTNER_EMAILS: dict[str, list[str]] | None = None


def partner_emails_for(folder: str, partner_name: str = "") -> list[str]:
    global _PARTNER_EMAILS
    import unicodedata

    if _PARTNER_EMAILS is None:
        _PARTNER_EMAILS = load_partner_emails()
    for key in (
        folder,
        unicodedata.normalize("NFC", folder or ""),
        unicodedata.normalize("NFD", folder or ""),
    ):
        if key and key in _PARTNER_EMAILS:
            return _PARTNER_EMAILS[key]
    # name fallback
    for k, emails in (_PARTNER_EMAILS or {}).items():
        if partner_name and partner_name in k:
            return emails
    return []


def queue_item_fields(c: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    """候補 dict から queue 保存用フィールドを組み立てる。"""
    body = str(c.get("body") or "")
    from_email = str(c.get("from_email") or "").strip()
    if not from_email:
        emails = partner_emails_for(str(c.get("folder") or ""), str(c.get("partner_name") or c.get("partner") or ""))
        if emails:
            from_email = emails[0]
    base = {
        "id": c["id"],
        "lane": c.get("lane") or "partner",
        "partner": c.get("partner_name") or c.get("partner") or "",
        "folder": c.get("folder") or "",
        "subject": c.get("subject") or "",
        "received_at": c.get("received_at") or "",
        "account": c.get("account") or "",
        # 宛先が m19m（admin へ転送で届いた物）かの見分け。落とすと Mac の push が admin のままにする（アイテム443）
        "to_account": c.get("to_account") or "",
        "gmail_thread_id": c.get("gmail_thread_id") or "",
        "gmail_message_id": c.get("gmail_message_id") or "",
        "from_email": from_email,
        "message_id_header": c.get("message_id_header") or "",
        "channel": c.get("channel") or ("Gmail" if (c.get("lane") or "partner") != "openchat" else ""),
        "channel_raw": c.get("channel_raw") or "",
        "original_body": body,
        **body_metadata(body, truncated=bool(c.get("body_truncated"))),
        # 判断デスクで「自分が送った1つ前のメール」を見せる（DB の payload.thread_context へ）
        "thread_context": compact_context(c.get("context"), body),
        "updated_at": now_iso(),
    }
    base.update(extra)
    return base


def upsert_item(queue: dict[str, Any], item: dict[str, Any]) -> None:
    items: list[dict[str, Any]] = queue["items"]
    for i, old in enumerate(items):
        if old.get("id") == item["id"]:
            # sent/skipped は上書きしない（新着で再オープンする場合のみ）
            if old.get("status") in ("sent", "skipped") and item.get("status") == "pending":
                if old.get("received_at") == item.get("received_at"):
                    return
            merged = {**old, **item}
            items[i] = merged
            return
    items.append(item)


def mark_status(item_id: str, status: str) -> None:
    queue = load_queue()
    found = False
    for it in queue["items"]:
        if str(it.get("id")) == str(item_id) or str(it.get("seq")) == str(item_id):
            it["status"] = status
            it["updated_at"] = now_iso()
            found = True
            break
    if not found:
        raise SystemExit(f"item not found: {item_id}")
    queue["updated_at"] = now_iso()
    save_json(QUEUE_PATH, queue)
    print(f"# marked {item_id} -> {status}")


def assign_seqs(queue: dict[str, Any]) -> None:
    """pending に通番を振る（ダッシュボード用）。既存 seq は維持。"""
    used = {it.get("seq") for it in queue["items"] if it.get("seq") is not None}
    n = 1
    for it in queue["items"]:
        if it.get("status") != "pending":
            continue
        if it.get("seq") is not None:
            continue
        while n in used:
            n += 1
        it["seq"] = n
        used.add(n)
        n += 1


def regenerate_dashboard() -> None:
    dash = REPO / "scripts" / "jarvis_triage_dashboard.py"
    if dash.is_file():
        subprocess.run([str(PY), str(dash), "--write"], check=False)


def process_candidates_heuristic(
    candidates: list[dict[str, Any]],
    *,
    dry_run: bool,
    limit: int,
) -> tuple[int, int]:
    """Gemini/Cursor なし: 未返信候補を pending としてキューへ（下書き空）。"""
    queue = load_queue()
    need = 0
    for c in candidates[:limit]:
        lane = c.get("lane") or "partner"
        label = c.get("folder") or c.get("from_email") or lane
        print(f"# candidate [heuristic/{lane}/{label}] {c['received_at']} {c['subject'][:60]}")
        if dry_run:
            print("  (dry-run) skip write")
            need += 1
            continue
        kind = c.get("kind") or ("chat" if (c.get("channel") or "") in ("Chatwork", "LINE", "iMessage") else "mail")
        if lane == "general":
            try:
                from jarvis_night_triage_general import classify_general_kind

                kind = classify_general_kind(
                    c.get("subject") or "",
                    c.get("body") or "",
                    c.get("from_email") or "",
                    list_unsubscribe=bool(c.get("list_unsubscribe")),
                    replied_before=c.get("replied_before", True) is not False,
                )
            except Exception:
                kind = "mail"
        priority = "high" if kind == "mail" else ("med" if lane == "partner" else "low")
        upsert_item(
            queue,
            queue_item_fields(
                c,
                {
                    "priority": priority,
                    "summary": (c.get("summary") or c.get("subject") or "")[:200],
                    "reason": "heuristic_unreplied_inbox",
                    "draft_text": "",
                    "draft_gemini": "",
                    "draft_cursor": "",
                    "status": "pending",
                    "engine": "heuristic",
                    "kind": kind,
                },
            ),
        )
        need += 1
    if not dry_run:
        assign_seqs(queue)
        save_json(QUEUE_PATH, queue)
    return need, 0


def process_candidates(
    candidates: list[dict[str, Any]],
    *,
    engine: str,
    compare: bool,
    model: str,
    api_key: str,
    dry_run: bool,
    limit: int,
    judge_only: bool,
) -> tuple[int, int]:
    queue = load_queue()
    drafted = 0
    judged_need = 0
    sleep_s = 1.0

    for c in candidates[:limit]:
        lane = c.get("lane") or "partner"
        label = c.get("folder") or c.get("from_email") or lane
        print(f"# candidate [{lane}/{label}] {c['received_at']} {c['subject'][:60]}")
        judge_prompt = build_judge_prompt(c)
        if dry_run:
            print("  (dry-run) skip LLM")
            continue
        try:
            judge_raw = generate_with_engine(engine if not compare else "gemini", judge_prompt, model, api_key)
            judge = extract_json_obj(judge_raw)
        except Exception as e:
            print(f"  ! judge failed: {e}", file=sys.stderr)
            continue
        needs = bool(judge.get("needs_reply"))
        print(f"  needs_reply={needs} priority={judge.get('priority')} summary={judge.get('summary')}")
        if not needs:
            upsert_item(
                queue,
                queue_item_fields(
                    c,
                    {
                        "seq": None,
                        "priority": judge.get("priority") or "low",
                        "summary": judge.get("summary") or c.get("summary") or "",
                        "reason": judge.get("reason") or "",
                        "draft_text": "",
                        "draft_gemini": "",
                        "draft_cursor": "",
                        "status": "skipped",
                        "engine": engine,
                    },
                ),
            )
            time.sleep(sleep_s)
            continue

        judged_need += 1
        if judge_only:
            upsert_item(
                queue,
                queue_item_fields(
                    c,
                    {
                        "priority": judge.get("priority") or "medium",
                        "summary": judge.get("summary") or "",
                        "reason": judge.get("reason") or "",
                        "draft_text": "",
                        "status": "pending",
                        "engine": engine,
                    },
                ),
            )
            time.sleep(sleep_s)
            continue

        draft_rules = draft_rule_lines(c)
        draft_prompt = build_draft_prompt(c, judge, draft_rules)
        draft_gemini = ""
        draft_cursor = ""
        draft_text = ""
        try:
            if compare:
                time.sleep(sleep_s)
                draft_gemini = generate_with_engine("gemini", draft_prompt, model, api_key)
                try:
                    draft_cursor = generate_with_engine("cursor", draft_prompt, model, api_key)
                except Exception as e:
                    draft_cursor = f"（Cursor Agent 失敗: {e}）"
                draft_text = draft_gemini
            else:
                time.sleep(sleep_s)
                draft_text = generate_with_engine(engine, draft_prompt, model, api_key)
                if engine == "gemini":
                    draft_gemini = draft_text
                else:
                    draft_cursor = draft_text
        except Exception as e:
            print(f"  ! draft failed: {e}", file=sys.stderr)
            continue

        upsert_item(
            queue,
            queue_item_fields(
                c,
                {
                    "priority": judge.get("priority") or "medium",
                    "summary": judge.get("summary") or "",
                    "reason": judge.get("reason") or "",
                    "draft_text": draft_text,
                    "draft_gemini": draft_gemini,
                    "draft_cursor": draft_cursor,
                    "draft_rules": [rid for rid, _t in draft_rules] or None,
                    "status": "pending",
                    "engine": "compare" if compare else engine,
                },
            ),
        )
        drafted += 1
        time.sleep(sleep_s)

    assign_seqs(queue)
    queue["updated_at"] = now_iso()
    if not dry_run:
        save_json(QUEUE_PATH, queue)
        regenerate_dashboard()
    return judged_need, drafted


def apply_draft_to_partner(seq_or_id: str) -> Path | None:
    queue = load_queue()
    item = None
    for it in queue["items"]:
        if str(it.get("seq")) == str(seq_or_id) or str(it.get("id")) == str(seq_or_id):
            item = it
            break
    if not item:
        raise SystemExit(f"item not found: {seq_or_id}")
    draft = (item.get("draft_text") or "").strip()
    if not draft:
        raise SystemExit("draft_text empty")
    lane = item.get("lane") or "partner"
    subject = item.get("subject") or ""
    channel = (item.get("channel") or "Gmail").strip() or "Gmail"
    if lane == "general":
        print(f"# lane=general (Gmail Reply)")
        print(f"# to: {item.get('from_email')}")
        print(f"# thread: {item.get('gmail_thread_id')}")
        print(f"# subject: {subject}")
        print("---DRAFT---")
        print(draft)
        print("---")
        print("# 承認後: python scripts/jarvis_night_triage.py --send-gmail " + str(seq_or_id))
        return None
    folder = item["folder"]
    partner_dir = partner_base() / folder
    partner_name = str(item.get("partner") or folder)

    if channel == "LINE":
        draft_name = "4.LINE送信下書き.txt"
        content = f"宛先: {partner_name}\n\n{draft}\n"
    elif channel == "Chatwork":
        draft_name = "4.Chatwork送信下書き.txt"
        content = f"{draft}\n"
    elif channel == "iMessage":
        draft_name = "4.送信下書き.txt"
        content = f"経路：iMessage\n\n{draft}\n"
    else:
        draft_name = "4.送信下書き.txt"
        if not subject.lower().startswith("re:"):
            subject_line = f"件名：Re: {subject}"
        else:
            subject_line = f"件名：{subject}"
        content = f"{subject_line}\n\n{draft}\n"

    rel = f"{PARTNER_BASE_REL}/{folder}/{draft_name}"
    data = content.encode("utf-8")
    draft_path = partner_dir / draft_name
    wrote_graph = False
    try:
        from jarvis_onedrive_graph import graph_configured, upload_file_graph

        if graph_configured():
            upload_file_graph(
                rel, data, content_type="text/plain; charset=utf-8"
            )
            wrote_graph = True
            print(f"# wrote draft (graph) -> {rel}")
    except Exception as e:
        print(f"# graph write fail: {e}", file=sys.stderr)
        if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
            raise

    # ローカル併写（Mac 同期フォルダ）。GHA では親が無いことが多い
    try:
        partner_dir.mkdir(parents=True, exist_ok=True)
        draft_path.write_text(content, encoding="utf-8")
        print(f"# wrote draft (local) -> {draft_path}")
    except Exception as e:
        if wrote_graph:
            print(f"# local mirror skip: {e}")
            draft_path = Path(rel)
        else:
            raise

    print(f"# partner folder: {folder}")
    print(f"# channel: {channel}")
    print(f"# subject: {subject}")
    return draft_path


def send_general_gmail(seq_or_id: str) -> None:
    from jarvis_night_triage_general import send_general_reply

    queue = load_queue()
    item = None
    for it in queue["items"]:
        if str(it.get("seq")) == str(seq_or_id) or str(it.get("id")) == str(seq_or_id):
            item = it
            break
    if not item:
        raise SystemExit(f"item not found: {seq_or_id}")
    if (item.get("lane") or "partner") != "general":
        raise SystemExit("lane is not general — use yoritoori_send for partners")
    draft = (item.get("draft_text") or "").strip()
    if not draft:
        raise SystemExit("draft_text empty")
    result = send_general_reply(item, draft)
    print(f"# sent gmail id={result.get('id')} to={result.get('to')}")
    mark_status(str(item.get("seq") or item.get("id")), "sent")
    regenerate_dashboard()


def contact_yaml_path() -> Path:
    return partner_base() / "000_共通" / "連絡先一覧.yaml"


def main() -> int:
    load_dotenv_private()
    ap = argparse.ArgumentParser(description="Jarvis night email triage")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-fetch", action="store_true")
    ap.add_argument("--engine", choices=("gemini", "cursor", "heuristic"), default=None)
    ap.add_argument("--compare-engines", action="store_true")
    ap.add_argument("--judge-only", action="store_true")
    ap.add_argument(
        "--allow-llm",
        action="store_true",
        help="Gemini/Cursor 判定・下書きを許可（非推奨・課金）。既定はヒューリスティックのみ。",
    )
    ap.add_argument("--lane", choices=("partner", "general", "all"), default="all")
    ap.add_argument(
        "--skip-partner-gmail",
        action="store_true",
        help="パートナー Gmail 未返信判定をスキップ（GHA 本線時）",
    )
    ap.add_argument(
        "--skip-partner-chatwork",
        action="store_true",
        help="パートナー Chatwork 未返信判定をスキップ（GHA 本線時。LINE/iMessage は継続）",
    )
    ap.add_argument("--limit", type=int, default=0, help="処理する候補の上限（0=config）")
    ap.add_argument("--lookback-days", type=int, default=0)
    ap.add_argument("--mark-sent", metavar="ID")
    ap.add_argument("--mark-skipped", metavar="ID")
    ap.add_argument("--mark-snoozed", metavar="ID")
    ap.add_argument("--apply-draft", metavar="ID", help="partner: 4.送信下書きへ / general: プレビュー表示")
    ap.add_argument("--send-gmail", metavar="ID", help="general のみ・承認後に Gmail Reply 送信")
    ap.add_argument("--list", action="store_true")
    ap.add_argument(
        "--comm-hub",
        action="store_true",
        help="LINE／iMessage を台帳へ書く（または JARVIS_NIGHT_COMM_HUB=1）。無指定は件数だけ出す dry-run",
    )
    ap.add_argument(
        "--no-gui",
        action="store_true",
        help="通知・ブラウザ起動をしない（JARVIS_NIGHT_TRIAGE_NO_GUI=1 と同じ。画面なし・SSH・CI 向け）",
    )
    args = ap.parse_args()
    if args.no_gui:
        os.environ["JARVIS_NIGHT_TRIAGE_NO_GUI"] = "1"

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)

    if args.mark_sent:
        mark_status(args.mark_sent, "sent")
        regenerate_dashboard()
        return 0
    if args.mark_skipped:
        mark_status(args.mark_skipped, "skipped")
        regenerate_dashboard()
        return 0
    if args.mark_snoozed:
        mark_status(args.mark_snoozed, "snoozed")
        regenerate_dashboard()
        return 0
    if args.apply_draft:
        apply_draft_to_partner(args.apply_draft)
        return 0
    if args.send_gmail:
        send_general_gmail(args.send_gmail)
        return 0
    if args.list:
        q = load_queue()
        for it in q.get("items", []):
            if it.get("status") != "pending":
                continue
            print(
                f"#{it.get('seq')} [{it.get('lane') or 'partner'}][{it.get('priority')}] "
                f"{it.get('folder') or it.get('from_email')} | "
                f"{it.get('received_at')} | {it.get('subject', '')[:50]}"
            )
        return 0

    cfg = load_config()
    if cfg.get("disabled") and not args.dry_run:
        print("# night triage disabled in config.json")
        return 0

    # 課金削減 2026-09: 既定は LLM なし（heuristic）。--allow-llm または config allow_llm のみ有効。
    allow_llm = bool(args.allow_llm) or bool(cfg.get("allow_llm"))
    no_gemini_env = (os.environ.get("JARVIS_TRIAGE_NO_GEMINI") or "1").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    if no_gemini_env and not args.allow_llm:
        allow_llm = False
    if args.compare_engines and not allow_llm:
        print("# --compare-engines requires --allow-llm; falling back to heuristic", file=sys.stderr)
        allow_llm = False

    engine = args.engine or cfg.get("engine") or ("heuristic" if not allow_llm else DEFAULT_ENGINE)
    if not allow_llm:
        engine = "heuristic"
    model = cfg.get("gemini_model") or DEFAULT_GEMINI_MODEL
    api_key = ""  # 従量の鍵は読まない（59_）
    limit = args.limit or int(cfg.get("max_drafts_per_run") or 15)
    lookback = args.lookback_days or int(cfg.get("lookback_days") or 90)
    general_lookback = int(cfg.get("general_lookback_days") or 14)

    do_partner = args.lane in ("partner", "all")
    do_general = args.lane in ("general", "all")

    if do_partner and not args.skip_fetch:
        rc = run_gmail_fetch(args.dry_run)
        if rc != 0:
            print(f"# fetch failed rc={rc}", file=sys.stderr)

    base = partner_base()
    print(f"# partner base: {base}")
    print(
        f"# engine: {engine} model={model} lane={args.lane} "
        f"llm={'on' if allow_llm else 'off'}"
    )

    all_cands: list[dict[str, Any]] = []
    chat_md_entries: list[dict[str, Any]] = []
    activities: list[dict[str, Any]] = []
    activity_lookback = int(cfg.get("activity_lookback_days") or ACTIVITY_LOOKBACK_DEFAULT)
    if do_partner:
        skip_pg = args.skip_partner_gmail or (
            (os.environ.get("JARVIS_NIGHT_TRIAGE_SKIP_PARTNER_GMAIL") or "").strip().lower()
            in ("1", "true", "yes", "on")
        )
        skip_cw = args.skip_partner_chatwork or (
            (os.environ.get("JARVIS_NIGHT_TRIAGE_SKIP_PARTNER_CHATWORK") or "").strip().lower()
            in ("1", "true", "yes", "on")
        )
        if skip_pg:
            print("# skip partner Gmail unreplied (GHA / --skip-partner-gmail)")
        if skip_cw:
            print("# skip partner Chatwork unreplied (GHA / --skip-partner-chatwork)")
        for folder, md in list_partner_mds(base):
            name = folder.split("_", 1)[-1] if "_" in folder else folder
            entries = parse_yoritoori(md, folder, name)
            chat_md_entries.extend(e for e in entries if chat_channel_kind(e.get("channel") or "") in ("LINE", "iMessage"))
            if not skip_pg:
                all_cands.extend(find_unreplied(entries, lookback))
            chat_cands = find_unreplied_chat(entries, lookback)
            if skip_cw:
                chat_cands = [c for c in chat_cands if (c.get("channel") or "") != "Chatwork"]
            all_cands.extend(chat_cands)
            activities.extend(find_recent_chat_activity(entries, activity_lookback))
        # パートナー活動: チャットは要返信キューへ昇格済みのため通常0件
        activities.sort(key=lambda x: x.get("received_at") or "", reverse=True)
        activities = activities[:ACTIVITY_PARTNER_MAX]
        n_mail = sum(1 for c in all_cands if c.get("lane") == "partner" and (c.get("channel") or "Gmail") == "Gmail")
        n_chat = sum(1 for c in all_cands if c.get("lane") == "partner" and (c.get("channel") or "") in ("Chatwork", "LINE", "iMessage"))
        print(f"# partner unreplied candidates: mail={n_mail} chat={n_chat}")
        print(f"# partner chat activity (legacy overview): {len(activities)}")

        oc_acts: list[dict[str, Any]] = []
        for group, md in list_openchat_mds(base):
            entries = parse_openchat_md(md, group)
            oc_acts.extend(find_recent_openchat_activity(entries, activity_lookback))
        oc_acts.sort(key=lambda x: x.get("received_at") or "", reverse=True)
        oc_acts = oc_acts[:ACTIVITY_OPENCHAT_MAX]
        print(f"# openchat activity: {len(oc_acts)}")
        activities.extend(oc_acts)

    if do_general:
        try:
            from jarvis_night_triage_general import find_general_unreplied

            g_cands = find_general_unreplied(
                contact_yaml=contact_yaml_path(),
                lookback_days=general_lookback,
                max_threads=int(cfg.get("general_max_threads") or 0) or None,
            )
            print(f"# general unreplied candidates: {len(g_cands)}")
            all_cands.extend(g_cands)
        except Exception as e:
            print(f"# general fetch failed: {e}", file=sys.stderr)

    all_cands.sort(key=lambda x: x.get("received_at") or "", reverse=True)
    print(f"# unreplied candidates total: {len(all_cands)}")

    queue = load_queue()
    existing = {it["id"]: it for it in queue.get("items", []) if it.get("id")}
    todo = []
    for c in all_cands:
        old = existing.get(c["id"])
        if old and old.get("status") in ("sent", "skipped") and not args.compare_engines:
            continue
        if old and old.get("status") == "pending" and old.get("draft_text") and not args.compare_engines:
            continue
        todo.append(c)

    print(f"# to process: {len(todo)} (limit {limit})")
    if engine == "heuristic" or not allow_llm:
        need, drafted = process_candidates_heuristic(
            todo,
            dry_run=args.dry_run,
            limit=limit,
        )
    else:
        need, drafted = process_candidates(
            todo,
            engine=engine,
            compare=args.compare_engines,
            model=model,
            api_key=api_key,
            dry_run=args.dry_run,
            limit=limit,
            judge_only=args.judge_only,
        )

    if do_partner:
        comm_apply = (
            args.comm_hub
            or (os.environ.get("JARVIS_NIGHT_COMM_HUB") or "").strip().lower() in ("1", "true", "yes", "on")
        ) and not args.dry_run
        try:
            import jarvis_comm_hub as hub

            r = hub.sync_chat_entries(
                chat_md_entries, all_cands, apply=comm_apply, lookback_days=lookback
            )
            print(f"# comm hub chat ({'apply' if comm_apply else 'dry-run'}): {r}", file=sys.stderr)
        except Exception as e:  # 台帳側の失敗で本線を止めない
            print(f"# comm hub chat soft-fail: {type(e).__name__}", file=sys.stderr)

    # Gmail: Dashboard 取込時点で既読（閉じ待ちにしない）。物件紹介は general に載らないため未読のまま → KURASHIFT 取込時。
    mail_items = [
        c
        for c in all_cands
        if (c.get("gmail_message_id") or "").strip()
        and (c.get("channel") or "Gmail") == "Gmail"
    ]
    if mail_items:
        try:
            from jarvis_night_triage_general import mark_gmail_read_for_items

            mr = mark_gmail_read_for_items(mail_items, dry_run=args.dry_run)
            print(
                f"# gmail read-on-ingest: ok={mr.get('ok')} "
                f"fail={mr.get('fail')} skip={mr.get('skip')}"
                + (" dry-run" if args.dry_run else "")
            )
        except Exception as e:
            print(f"# gmail read-on-ingest failed: {e}", file=sys.stderr)

    if do_partner and not args.dry_run:
        queue = load_queue()
        n_act = replace_activity_items(queue, activities)
        assign_seqs(queue)
        save_json(QUEUE_PATH, queue)
        print(f"# activity items saved: {n_act}")
    elif do_partner and args.dry_run:
        print(f"# dry-run: would save {len(activities)} activity items")

    msg = f"要返信 {need} / 下書き {drafted} / 候補 {len(all_cands)}"
    print(f"# done: {msg}")
    if not args.dry_run:
        queue_after = load_queue()
        pending = pending_items(queue_after)
        hint = pending_partner_hint(pending)
        notify_body = msg
        if pending:
            notify_body = f"{msg}"
            if hint:
                notify_body = f"要返信 {len(pending)} 件 — {hint}"
            elif need:
                notify_body = f"要返信 {need} / 下書き {drafted} — pending {len(pending)}"
        macos_notify("Jarvis 夜間トリアージ", notify_body)
        # ブラウザは夜間に開かない（ユーザーが開いた最初のタイミングは morning-open 側）
        print("# dashboard open: skipped at batch (morning-open handles first open of day)")
        # 返信済みの LINE／iMessage を閉じる（push は閉じた行を pending に戻さない）
        if do_partner:
            try:
                print(f"# replied chat closed: {close_replied_chat_pending(chat_md_entries)}")
            except Exception as e:  # 閉じられなくても本線を止めない
                print(f"# replied chat close soft-fail: {type(e).__name__}", file=sys.stderr)
        # 自分用 Supabase（jarvis-dashboard）へ push（SERVICE_ROLE 未設定ならスキップ）
        try:
            push = REPO / "scripts" / "jarvis_dashboard_push.py"
            if push.is_file() and (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip():
                r = subprocess.run(
                    [sys.executable, str(push)],
                    cwd=str(REPO),
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                print(f"# supabase push: exit={r.returncode} {(r.stderr or r.stdout or '')[-200:]}")
                catchup = REPO / "scripts" / "jarvis_triage_yoritoori_catchup.py"
                if catchup.is_file():
                    c = subprocess.run(
                        [sys.executable, str(catchup)],
                        cwd=str(REPO),
                        capture_output=True,
                        text=True,
                        timeout=300,
                    )
                    print(
                        f"# yoritoori catchup: exit={c.returncode} "
                        f"{(c.stderr or c.stdout or '')[-200:]}"
                    )
            else:
                print("# supabase push: skipped (JARVIS_SUPABASE_SERVICE_ROLE_KEY unset)")
        except Exception as e:
            print(f"# supabase push failed: {e}")
        # T3: メール要対応 → Slack #consult（116・失敗しても本処理は止めない）
        try:
            ma = REPO / "scripts" / "jarvis_mail_action_slack_post.py"
            if ma.is_file() and not (
                os.environ.get("JARVIS_MAIL_ACTION_SLACK_DISABLE") or ""
            ).strip():
                m = run_mail_action_slack(ma)
                print(
                    f"# mail_action_slack: exit={m.returncode} "
                    f"{(m.stderr or m.stdout or '')[-200:]}"
                )
                # stderr の警告で統計が切れるため、除外の内訳は専用の1行で残す
                for ln in (m.stdout or "").splitlines():
                    if ln.startswith("# skip_summary:"):
                        print(ln)
        except Exception as e:
            print(f"# mail_action_slack soft-fail: {e}")
        # ops: pending が多い／queue が止まったときだけ #ops に1日1回（Todoist には起票しない）
        try:
            opsr = REPO / "scripts" / "jarvis_night_triage_ops_report.py"
            if opsr.is_file():
                o = subprocess.run(
                    [sys.executable, str(opsr), "--post"],
                    cwd=str(REPO),
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                print(
                    f"# night_triage_ops_report: exit={o.returncode} "
                    f"{(o.stderr or o.stdout or '')[-200:]}"
                )
        except Exception as e:
            print(f"# night_triage_ops_report soft-fail: {e}")
        logf = LOG_DIR / f"run_{datetime.now(JST).strftime('%Y%m%d_%H%M%S')}.log"
        logf.write_text(
            json.dumps(
                {
                    "at": now_iso(),
                    "engine": engine if not args.compare_engines else "compare",
                    "llm": allow_llm,
                    "lane": args.lane,
                    "candidates": len(all_cands),
                    "need": need,
                    "drafted": drafted,
                    "pending": len(pending),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
