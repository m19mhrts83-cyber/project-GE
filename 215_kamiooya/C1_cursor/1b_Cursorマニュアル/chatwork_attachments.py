"""Chatwork 送信の添付ファイル（2026-12-23）。

パートナーフォルダの送信添付フォルダ（3.送信添付 / 送信添付）に置いたファイルを、
本文の送信と同じ部屋へ Chatwork API（POST /rooms/{room_id}/files）で送る。
送ったファイルは 送信添付(過去)/YYYY-MM-DD/ へ移す（メール送信の yoritoori_send と同じ置き場）。

投稿の形: 本文を通常のメッセージで1件 → ファイルごとに1件（ファイルの投稿には本文を付けない）。
  - 受け手は先に本文（[To] 宛先・説明・「添付：…」）を読み、その下にファイルが並ぶ
  - [To]/[toall] の通知は本文のメッセージで確実に飛ぶ（ファイル投稿の message に長文を載せない）
  - 本文が長くても、ファイルのプレビューの上に本文が挟まらず読みやすい

google 系のライブラリに依存しない（CI でテストするため）。requests の Session は呼び出し側から渡す。
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from yoritoori_utils import resolve_attach_dir, resolve_past_attach_dir

API_BASE = "https://api.chatwork.com/v2"
# Chatwork のファイルアップロード上限（1ファイル 5MB）
MAX_FILE_BYTES = 5 * 1024 * 1024
EXCLUDE_NAMES = {".gitkeep", ".DS_Store", "Thumbs.db", "desktop.ini"}


class AttachmentError(Exception):
    """送る前に止める理由（大きすぎる・空のファイルなど）。"""


@dataclass
class SendResult:
    message_sent: bool = False
    message_id: str = ""
    sent_files: list[Path] = field(default_factory=list)
    failed_file: Path | None = None
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


def attach_dir_for(partner_dir: Path) -> Path:
    return resolve_attach_dir(Path(partner_dir))


def collect_attachments(attach_dir: Path) -> list[Path]:
    """送信添付フォルダ直下のファイル（名前順）。隠しファイル・フォルダは対象外。無ければ空。"""
    attach_dir = Path(attach_dir)
    if not attach_dir.is_dir():
        return []
    files = [
        p
        for p in attach_dir.iterdir()
        if p.is_file() and p.name not in EXCLUDE_NAMES and not p.name.startswith(".")
    ]
    return sorted(files, key=lambda p: p.name)


def human_size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f}MB"
    if n >= 1024:
        return f"{n / 1024:.0f}KB"
    return f"{n}B"


def check_attachments(files: list[Path], max_bytes: int = MAX_FILE_BYTES) -> None:
    """1つでも上限超え・空のファイルがあれば AttachmentError（何も送らない）。"""
    problems = []
    for p in files:
        size = p.stat().st_size
        if size > max_bytes:
            problems.append(f"{p.name}（{human_size(size)}）が上限 {human_size(max_bytes)} を超えています")
        elif size == 0:
            problems.append(f"{p.name} が空のファイルです")
    if problems:
        raise AttachmentError("添付を送れません: " + " / ".join(problems))


def describe_plan(
    *, room_label: str, room_kind: str, room_id: str, body: str, files: list[Path], files_only: bool = False
) -> str:
    """--dry-run 用。送り先・本文・添付の一覧（送る順）。"""
    lines = [f"送り先: {room_kind}「{room_label}」（room_id={room_id}）"]
    if files_only:
        lines.append("本文: 送らない（添付だけを送る --files-only）")
    else:
        lines.append(f"本文（{len(body)}文字）:")
        lines.append("-----")
        lines.append(body)
        lines.append("-----")
    if files:
        lines.append(f"添付 {len(files)} 件（本文の後に、1ファイル1件で送る）:")
        for i, p in enumerate(files, 1):
            lines.append(f"  {i}. {p.name}（{human_size(p.stat().st_size)}）")
    else:
        lines.append("添付: なし（本文だけ）")
    return "\n".join(lines)


def post_message(session, token: str, room_id: str, body: str, timeout: int = 60) -> str:
    r = session.post(
        f"{API_BASE}/rooms/{room_id}/messages",
        headers={"X-ChatWorkToken": token},
        data={"body": body},
        timeout=timeout,
    )
    if not r.ok:
        raise RuntimeError(f"Chatwork API エラー（本文）: {r.status_code} {r.text}")
    try:
        return str((r.json() or {}).get("message_id", ""))
    except ValueError:
        return ""


def post_file(session, token: str, room_id: str, path: Path, timeout: int = 120) -> None:
    with open(path, "rb") as fh:
        r = session.post(
            f"{API_BASE}/rooms/{room_id}/files",
            headers={"X-ChatWorkToken": token},
            files={"file": (path.name, fh)},
            timeout=timeout,
        )
    if not r.ok:
        raise RuntimeError(f"Chatwork API エラー（添付 {path.name}）: {r.status_code} {r.text}")


def send_with_attachments(
    session, token: str, room_id: str, body: str, files: list[Path], *, files_only: bool = False
) -> SendResult:
    """本文1件 → ファイルごとに1件。途中で失敗したら、そこで止めて送れた分を返す。"""
    res = SendResult()
    if not files_only:
        try:
            res.message_id = post_message(session, token, room_id, body)
        except RuntimeError as e:
            res.error = str(e)
            return res
        res.message_sent = True
    for p in files:
        try:
            post_file(session, token, room_id, p)
        except RuntimeError as e:
            res.failed_file = p
            res.error = str(e)
            return res
        res.sent_files.append(p)
    return res


def move_sent_files(partner_dir: Path, files: list[Path], *, now: datetime | None = None) -> Path | None:
    """送ったファイルを 送信添付(過去)/YYYY-MM-DD/ へ移す。同名があれば _1, _2 を付ける。"""
    if not files:
        return None
    day = (now or datetime.now()).strftime("%Y-%m-%d")
    dest_dir = resolve_past_attach_dir(Path(partner_dir)) / day
    dest_dir.mkdir(parents=True, exist_ok=True)
    for p in files:
        dest = dest_dir / p.name
        i = 1
        while dest.exists():
            dest = dest_dir / f"{p.stem}_{i}{p.suffix}"
            i += 1
        shutil.move(str(p), str(dest))
    return dest_dir


def attachment_record_line(names: list[str]) -> str:
    """5.やり取り.md に残す1行（メール送信の記録と同じ書き方）。"""
    if not names:
        return ""
    return "**添付ファイル**: " + ", ".join(names)
