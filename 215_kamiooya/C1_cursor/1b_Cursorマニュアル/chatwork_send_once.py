#!/usr/bin/env python3
"""806 神大家AI推進: 送信下書きを Chatwork ルームへ POST し、やり取り.md に追記する。

複数ルーム紐付け時は --room で送信先を明示する（未指定はエラー）。

添付（2026-12-23）: パートナーフォルダの 3.送信添付/（無ければ 送信添付/）に置いたファイルを、
本文の後に同じ部屋へ1ファイル1件で送る（chatwork_attachments.py）。送ったファイルは
送信添付(過去)/YYYY-MM-DD/ へ移し、5.やり取り.md に添付のファイル名も残す。添付が無ければ本文だけ。
1ファイル 5MB を超える・空のファイルがある時は、何も送らずに止める。
送る前の確認は --dry-run（送り先・本文・添付の一覧を出すだけで、送信も移動もしない）。
他のパートナーは --folder P8xx_… で同じ形で使える（chatwork_room_id が1つならそのまま、複数なら --room-id）。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import requests
import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from yoritoori_send import parse_draft, base_path, contact_path, trigger_editor_save_all  # noqa: E402
from chatwork_attachments import (  # noqa: E402
    AttachmentError,
    attach_dir_for,
    attachment_record_line,
    check_attachments,
    collect_attachments,
    describe_plan,
    move_sent_files,
    send_with_attachments,
)
from yoritoori_utils import (  # noqa: E402
    YORITOORI_FILENAME,
    default_yoritoori_base_dir,
    insert_after_timeline_heading,
    make_summary,
)

# 正本は OneDrive（P806_ 等）。環境変数未指定時はリポ側（旧名 806_）ではなく OneDrive を見る。
if not os.environ.get("YORITOORI_BASE_PATH"):
    base_path = default_yoritoori_base_dir()
    if not os.environ.get("CONTACT_LIST_PATH"):
        _od_contact = base_path / "000_共通" / "連絡先一覧.yaml"
        if _od_contact.exists():
            contact_path = _od_contact

FOLDER_806 = "P806_神大家AI推進"
ROOM_ALIASES = {
    "meguro": "422374412",
    "meeting": "422374412",
    "dm": "422374412",
    "目黒": "422374412",
    "group": "439357504",
    "スクール": "439357504",
    "グループ": "439357504",
    "watabe": "410050275",
    "渡部": "410050275",
    "わたべ": "410050275",
    "わたなべ": "410050275",
}


def load_env():
    p = SCRIPT_DIR / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*([^#=]+)\s*=\s*(.+?)\s*$", line)
        if m:
            k, v = m.group(1).strip(), m.group(2).strip().strip("\"'")
            if v:
                os.environ[k] = v


def _normalize_room_ids(raw) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    text = str(raw or "").strip()
    if not text:
        return []
    if "," in text:
        return [x.strip() for x in text.split(",") if x.strip()]
    return [text]


def _room_name_map(partner: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    raw = partner.get("chatwork_rooms", {})
    if isinstance(raw, dict):
        for rid, name in raw.items():
            key = str(rid).strip()
            label = str(name).strip()
            if key and label:
                out[key] = label
    return out


def _chatwork_channel_label(room_name: str) -> str:
    name = (room_name or "").strip()
    if name:
        return f"Chatwork・{name}"
    return "Chatwork"


def resolve_room(
    partner: dict, *, room: str | None, room_id: str | None, folder: str = FOLDER_806
) -> tuple[str, str]:
    """(room_id, room_name) を返す。複数ルームで未指定なら SystemExit。

    --room の別名（meguro 等）は 806 専用。他のパートナーは表示名の部分一致か --room-id。
    """
    room_ids = _normalize_room_ids(partner.get("chatwork_room_id"))
    names = _room_name_map(partner)

    # 連絡先一覧.yaml の chatwork_room_id が正本。未登録のまま alias / --room-id で
    # 送信できてしまうと誤送信につながるため、空なら送信しない。
    if not room_ids:
        print(
            f"エラー: {folder} の chatwork_room_id が連絡先一覧.yaml に登録されていません。"
            " 先に登録してから再実行してください。",
            file=sys.stderr,
        )
        sys.exit(1)

    if room_id:
        rid = str(room_id).strip()
        if rid not in room_ids:
            print(f"エラー: room_id={rid} は {folder} の登録ルームではありません。", file=sys.stderr)
            sys.exit(1)
        return rid, names.get(rid, rid)

    if room:
        key = room.strip()
        rid = None
        if folder == FOLDER_806:
            rid = ROOM_ALIASES.get(key) or ROOM_ALIASES.get(key.lower())
        if not rid:
            # 表示名の部分一致
            for registered_id, label in names.items():
                if key in label or label in key:
                    rid = registered_id
                    break
        if not rid:
            print(
                f"エラー: --room '{room}' を解決できません。"
                " meguro（目黒）/ group（スクール運営）/ watabe（渡部 拓哉）を指定してください。",
                file=sys.stderr,
            )
            sys.exit(1)
        if rid not in room_ids:
            print(f"エラー: room_id={rid} は {folder} の登録ルームではありません。", file=sys.stderr)
            sys.exit(1)
        return rid, names.get(rid, rid)

    if len(room_ids) == 1:
        rid = room_ids[0]
        return rid, names.get(rid, rid)

    print("エラー: Chatwork 送信先が複数あります。--room を指定してください。", file=sys.stderr)
    print("  目黒さん（1:1）     → --room meguro", file=sys.stderr)
    print("  スクール運営グループ → --room group", file=sys.stderr)
    print("  渡部さん（1:1）     → --room watabe", file=sys.stderr)
    for rid in room_ids:
        print(f"    room_id={rid}  名前: {names.get(rid, '（未設定）')}", file=sys.stderr)
    sys.exit(1)


def append_chatwork_block(
    folder_path: str,
    partner_name: str,
    subject: str,
    body: str,
    *,
    room_name: str = "",
    attachment_names: list[str] | None = None,
) -> None:
    md_path = base_path / folder_path / YORITOORI_FILENAME
    if not md_path.exists():
        raise FileNotFoundError(str(md_path))
    date_str = datetime.now().strftime("%Y/%m/%d %H:%M")
    summary = make_summary(body, max_len=50)
    subject_block = f"**件名**: {subject}\n" if subject else ""
    channel = _chatwork_channel_label(room_name)
    attach_line = attachment_record_line(attachment_names or [])
    if not body.strip() and attach_line:
        summary = "添付だけを送信"
    attach_block = f"\n\n{attach_line}" if attach_line else ""
    block = f"""

### {date_str}｜{partner_name}｜自分から送信（{channel}）｜{summary}

{subject_block}{body}{attach_block}

---
"""
    content = md_path.read_text(encoding="utf-8")
    # 説明文中の `## やり取り（時系列）` ではなく、行頭の見出しの直下に入れる
    content = insert_after_timeline_heading(content, block)
    md_path.write_text(content, encoding="utf-8")


def _room_kind(room_id: str) -> str:
    return "グループ" if room_id == ROOM_ALIASES["group"] else "個人チャット"


def main():
    parser = argparse.ArgumentParser(description="パートナーの Chatwork 送信（本文＋送信添付フォルダのファイル）")
    parser.add_argument(
        "--room",
        help="送信先（806）: meguro=目黒 啓太（1:1）, group=スクール運営, watabe=渡部 拓哉（1:1）",
    )
    parser.add_argument("--room-id", help="room_id を直接指定（上級者用・806 以外で部屋が複数の時）")
    parser.add_argument("--folder", default=FOLDER_806, help=f"パートナーフォルダ名（既定 {FOLDER_806}）")
    parser.add_argument("--dry-run", action="store_true", help="送り先・本文・添付の一覧を出すだけ（送らない・動かさない）")
    parser.add_argument(
        "--files-only",
        action="store_true",
        help="本文は送らず、送信添付フォルダのファイルだけ送る（添付の送信が途中で止まった時の続き）",
    )
    args = parser.parse_args()

    load_env()
    token = os.environ.get("CHATWORK_API_TOKEN", "").strip()
    if not token and not args.dry_run:
        print("エラー: CHATWORK_API_TOKEN が .env にありません。", file=sys.stderr)
        sys.exit(1)

    cfg = yaml.safe_load(contact_path.read_text(encoding="utf-8"))
    partner = next(
        (p for p in cfg.get("partners", []) if p.get("folder") == args.folder),
        None,
    )
    if not partner:
        print(f"エラー: {args.folder} が連絡先一覧にありません。", file=sys.stderr)
        sys.exit(1)

    room_id, room_name = resolve_room(partner, room=args.room, room_id=args.room_id, folder=args.folder)

    folder_path = partner["folder"]
    partner_name = partner["name"]
    partner_dir = base_path / folder_path
    draft_path = partner_dir / "4.送信下書き.txt"
    if not trigger_editor_save_all():
        msg = "Cursor の「すべて保存」に失敗しました。Cursor を前面にして再実行してください。"
        if not args.dry_run:
            print(f"エラー: {msg}", file=sys.stderr)
            sys.exit(1)
        print(f"警告: {msg}（--dry-run なので続けます。保存前の内容かもしれません）", file=sys.stderr)

    subject, body = ("", "") if args.files_only else parse_draft(draft_path)
    attach_dir = attach_dir_for(partner_dir)
    files = collect_attachments(attach_dir)
    if args.files_only and not files:
        print(f"エラー: --files-only ですが、送信添付フォルダにファイルがありません: {attach_dir}", file=sys.stderr)
        sys.exit(1)
    if not args.files_only and not body.strip():
        if not args.dry_run:
            print("エラー: 送信下書きが空です。", file=sys.stderr)
            sys.exit(1)
        print("警告: 送信下書きが空です（このままでは送れません。--dry-run なので一覧だけ出します）。", file=sys.stderr)
    try:
        check_attachments(files)
    except AttachmentError as e:
        print(f"エラー: {e}。何も送っていません（大きいファイルはリンクで共有してください）。", file=sys.stderr)
        sys.exit(1)

    label = room_name or room_id
    kind = _room_kind(room_id)
    if args.dry_run:
        print("【送信前の確認（--dry-run）: まだ何も送っていません】")
        print(describe_plan(room_label=label, room_kind=kind, room_id=room_id, body=body, files=files, files_only=args.files_only))
        print(f"添付フォルダ: {attach_dir}")
        return

    res = send_with_attachments(requests, token, room_id, body, files, files_only=args.files_only)
    sent_names = [p.name for p in res.sent_files]
    if res.message_sent or res.sent_files:
        append_chatwork_block(
            folder_path, partner_name, subject, body, room_name=room_name, attachment_names=sent_names
        )
        moved_to = move_sent_files(partner_dir, res.sent_files)
    else:
        moved_to = None
    if res.message_sent:
        # 送った文はやり取り.mdに移したので、下書きは空にする（同じ文の二重送信も防ぐ）
        draft_path.write_text("", encoding="utf-8")

    # 送信報告には送り先（グループか個人か）を必ず書く（2026-11-20: 個人チャットを見て「届いていない」と誤解した件）
    if not res.ok:
        print(f"エラー: {res.error}", file=sys.stderr)
        if res.message_sent or res.sent_files:
            done = ("本文" if res.message_sent else "") + (f"・添付 {len(sent_names)} 件" if sent_names else "")
            print(
                f"送り先: {kind}「{label}」（room_id={room_id}）には {done.strip('・')} まで送り、5.やり取り.md に記録しました。"
                " 残りの添付は送信添付フォルダに残っています。直したら --files-only で続きを送ってください。",
                file=sys.stderr,
            )
        else:
            print("何も送っていません。", file=sys.stderr)
        sys.exit(1)

    parts = ["本文"] if res.message_sent else []
    if sent_names:
        parts.append(f"添付 {len(sent_names)} 件（{', '.join(sent_names)}）")
    tail = "5.やり取り.md に追記し、"
    tail += "送信下書きを空にしました。" if res.message_sent else "送信下書きはそのままです。"
    if moved_to:
        tail += f" 添付は {moved_to.parent.name}/{moved_to.name}/ へ移しました。"
    print(f"Chatwork へ {' と '.join(parts)} を送信しました。送り先: {kind}「{label}」（room_id={room_id}）。{tail}")
    if res.message_id:
        print({"message_id": res.message_id})


if __name__ == "__main__":
    main()
