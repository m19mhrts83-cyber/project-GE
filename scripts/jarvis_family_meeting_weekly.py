#!/usr/bin/env python3
"""家族会議・週次: Genspark 議事録 → Drive ＋ Notion 掲載用 Markdown 準備。

何をする物か:
  Genspark AI Meeting Notes から会議を1件取り、議事録の Markdown を Drive のフォルダへ置く
  （NotebookLM のソース用）。Notion・Slack・NotebookLM には書かない。AI は呼ばない。
  Notion 掲載順は「インフォ画像 → 議事録要約本文」（MDファイル添付はしない）。
  日曜夜の自動の流れは friday_family_meeting_weekly.py で、この中の関数を使う。

入力（引数）:
  --attach-minutes           取得して保存する（無ければ使い方を出して終わる）
  --dry-run                  Genspark は読みに行くが、ファイルは書かず、選んだ会議と保存先だけ表示する
  会議の選び方（上が優先）:
    --task-id ID             Genspark の meeting task id
    --genspark-url URL／--project-id ID  共有 URL かその id
    --keyword 語 --date YYYY-MM-DD       検索（--date 以降。題名に「家族会議」を含む物を先に選ぶ）。
                             その日より後の会議が選ばれることもあるので、--dry-run の created_at で確かめる
  --date は保存するファイル名の日付にもなる（無ければ会議の日時）
  --copy-dir DIR             作業用コピーの置き場（既定 /tmp）
  --print-notion-hint・--notion-page-id  Notion に載せる手順の案内を出す（載せる作業はしない）

出力:
  <Drive の根>/<フォルダ>/議事録/YYYYMMDD_家族会議_Genspark議事録.md。同じ名前があれば上書きする
  （手で直した版があるかは --dry-run で分かる）。同じ物を --copy-dir にも置く。
  stdout に題名と要約の抜粋が出るので、公開の場所へ貼らない。
  終了コード: 0 終了／1 会議が無い・取得できない・設定や Drive が無い／2 引数の誤り

設定:
  Drive の根   NOTEBOOKLM_DRIVE_ROOT（環境変数 → .env.jarvis_private）
               → config/notebooklm_studio.yaml の drive_root。根が無い（未マウント等）時は作らずに止まる
  フォルダ     config/notebooklm_studio.yaml の notebooks.family_meeting_weekly.drive_folder
               → config/notion_family_coaching.yaml の weekly_log_pattern.drive_folder → 13_家族会議_週次
  GSK_API_KEY  Genspark の鍵（秘密。環境変数 → .env.jarvis_private）。gsk コマンドも要る

画面（ブラウザ）:
  使わない。Selenium も使わない（selenium_env は共用の Python 環境の名前）。画面ロック中でも動く作り。

例:
  cd ~/git-repos
  export PATH="$HOME/.local/bin:$HOME/.genspark-tool-cli/bin:$PATH"

  # 予行（書き込みなし）→ よければ --dry-run を外す
  ~/selenium_env/venv/bin/python scripts/jarvis_family_meeting_weekly.py \\
    --attach-minutes --date 2030-01-06 --dry-run

  # 共有 URL 指定＋Notion 用の案内
  ~/selenium_env/venv/bin/python scripts/jarvis_family_meeting_weekly.py \\
    --attach-minutes --genspark-url \\
    'https://www.genspark.ai/meetingnotes/SharedMeetingNotes?id=<project_id>' \\
    --print-notion-hint --notion-page-id <日付ページID>

テスト: scripts/tests/test_jarvis_family_meeting_weekly.py（ネット・Drive・鍵なし）
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_genspark_meeting_fetch as gsk  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

FAMILY_YAML = REPO / "config" / "notion_family_coaching.yaml"
STUDIO_YAML = REPO / "config" / "notebooklm_studio.yaml"
DEFAULT_DRIVE_FOLDER = "13_家族会議_週次"
DEFAULT_COPY_DIR = "/tmp"


class SettingsError(ValueError):
    """設定か置き場が足りない（値は文に入れない。Drive の根はメールを含むことがある）。"""


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def studio_drive_root() -> Path:
    """config/notebooklm_studio.yaml の drive_root。Studio がインフォを書き出す根でもある。"""
    raw = str(_load_yaml(STUDIO_YAML).get("drive_root") or "").strip()
    if not raw:
        raise SettingsError(
            "Drive の根が未設定です。NOTEBOOKLM_DRIVE_ROOT か "
            "config/notebooklm_studio.yaml の drive_root で指定してください"
        )
    return Path(raw).expanduser()


def __getattr__(name: str) -> Any:
    # friday_family_meeting_weekly.py が Studio の出力を探す時に fmw.DRIVE_ROOT を読む。
    # 使う時に設定を読む（設定の誤りで import ごと落ちると、失敗の通知も出せないため）。
    if name == "DRIVE_ROOT":
        return studio_drive_root()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def minutes_drive_root() -> Path:
    raw = personal_value("NOTEBOOKLM_DRIVE_ROOT").strip()
    return Path(raw).expanduser() if raw else studio_drive_root()


def drive_folder_name() -> str:
    cfg = _load_yaml(FAMILY_YAML)
    weekly = cfg.get("weekly_log_pattern") if isinstance(cfg.get("weekly_log_pattern"), dict) else {}
    studio = _load_yaml(STUDIO_YAML)
    notebooks = studio.get("notebooks") if isinstance(studio.get("notebooks"), dict) else {}
    meta = notebooks.get("family_meeting_weekly") if isinstance(notebooks.get("family_meeting_weekly"), dict) else {}
    return str(meta.get("drive_folder") or weekly.get("drive_folder") or DEFAULT_DRIVE_FOLDER).strip()


def resolve_drive_minutes_dir(*, create: bool = True) -> Path:
    root = minutes_drive_root()
    if not root.is_dir():
        # 無い根を作ると、Drive に上がらない普通のフォルダへ書いて成功に見えてしまう
        raise SettingsError(
            "Drive の根のフォルダがありません。Google Drive が起動しているか、"
            "NOTEBOOKLM_DRIVE_ROOT／config/notebooklm_studio.yaml の drive_root を確認してください"
        )
    out = root / drive_folder_name() / "議事録"
    if create:
        out.mkdir(parents=True, exist_ok=True)
    return out


def extract_project_id(url_or_id: str) -> str:
    s = (url_or_id or "").strip()
    if not s:
        return ""
    if re.fullmatch(r"[0-9a-fA-F-]{36}", s):
        return s
    q = parse_qs(urlparse(s).query)
    for key in ("id", "project_id"):
        vals = q.get(key) or []
        if vals and vals[0]:
            return vals[0].strip()
    m = re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", s)
    return m.group(0) if m else ""


def find_meeting(
    *,
    keyword: str,
    date_from: str | None,
    project_id: str | None,
    task_id: str | None,
) -> dict[str, Any]:
    """Return shaped get payload (full). Prefer task_id / project_id; else search."""
    if task_id:
        raw = gsk.run_gsk(
            ["get", "--task_id", task_id, "--detail_level", "full"]
        )
        return gsk.shape_get(raw, "full")

    if project_id:
        # SharedMeetingNotes?id=… は project_id（meeting task id とは別）
        raw = gsk.run_gsk(
            [
                "get",
                "--project_id",
                project_id,
                "--detail_level",
                "full",
            ]
        )
        return gsk.shape_get(raw, "full")

    args = ["search", "--keyword", keyword, "--page_size", "20"]
    if date_from:
        args.extend(["--date_from", date_from])
    raw = gsk.run_gsk(args)
    shaped = gsk.shape_list_or_search(raw)
    notes = shaped.get("notes") or []
    if not notes:
        raise SystemExit("該当する Genspark meeting がありません")

    chosen_id = None
    for n in notes:
        title = str(n.get("title") or "")
        if "家族会議" in title:
            chosen_id = n.get("id")
            break
    chosen_id = chosen_id or notes[0].get("id")
    if not chosen_id:
        raise SystemExit("meeting id を特定できませんでした")
    raw = gsk.run_gsk(
        ["get", "--task_id", str(chosen_id), "--detail_level", "full"]
    )
    return gsk.shape_get(raw, "full")


def meeting_to_markdown(shaped: dict[str, Any]) -> str:
    title = shaped.get("title") or "家族会議"
    project_id = shaped.get("project_id") or ""
    project_url = shaped.get("project_url") or (
        f"https://www.genspark.ai/agents?id={project_id}" if project_id else ""
    )
    share = (
        f"https://www.genspark.ai/meetingnotes/SharedMeetingNotes?id={project_id}"
        if project_id
        else ""
    )
    summary = shaped.get("summary") or ""
    if not isinstance(summary, str):
        summary = json.dumps(summary, ensure_ascii=False, indent=2)
    return (
        f"# {title}\n\n"
        f"- 日時: {shaped.get('created_at') or '—'}\n"
        f"- 時間: {shaped.get('duration_human') or '—'}\n"
        f"- Genspark: {project_url}\n"
        f"- Meeting ID: {shaped.get('id') or '—'}\n"
        f"- 共有: {share}\n\n"
        f"---\n\n"
        f"{summary.strip()}\n"
    )


def date_stamp_from_meeting(shaped: dict[str, Any], override: str | None) -> str:
    if override:
        s = override.strip().replace("/", "-")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return s.replace("-", "")
        if re.fullmatch(r"\d{8}", s):
            return s
    created = str(shaped.get("created_at") or "")
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", created)
    if m:
        return f"{m.group(1)}{m.group(2)}{m.group(3)}"
    return datetime.now().strftime("%Y%m%d")


def minutes_filename(date_stamp: str) -> str:
    return f"{date_stamp}_家族会議_Genspark議事録.md"


def write_minutes_md(shaped: dict[str, Any], date_stamp: str) -> Path:
    md = meeting_to_markdown(shaped)
    dest = resolve_drive_minutes_dir() / minutes_filename(date_stamp)
    dest.write_text(md, encoding="utf-8")
    # docs ミラーは容量方針上不要（Drive 正本）
    return dest


def print_summary_block(shaped: dict[str, Any], md_path: Path) -> None:
    print("📎 家族会議・週次（議事録）")
    print(f"- title: {shaped.get('title')}")
    print(f"- meeting_id: {shaped.get('id')}")
    print(f"- project_id: {shaped.get('project_id')}")
    print(f"- md: {md_path}")
    summary = shaped.get("summary")
    if isinstance(summary, str) and summary.strip():
        lines = [ln for ln in summary.strip().splitlines() if ln.strip()][:8]
        print("- 要約抜粋:")
        for ln in lines:
            print(f"  {ln[:120]}")


def print_notion_hint(md_path: Path, shaped: dict[str, Any], page_id: str | None) -> None:
    project_id = shaped.get("project_id") or ""
    share = (
        f"https://www.genspark.ai/meetingnotes/SharedMeetingNotes?id={project_id}"
        if project_id
        else ""
    )
    print()
    print("📎 Notion 掲載ヒント")
    if page_id:
        print(f"- page_id: {page_id}")
    print("- 順番（必須）: 1) 週次インフォ画像 → 2) 議事録要約をページ内本文で掲載")
    print("- 議事録は MD ファイル添付しない（Drive/NLM 用 MD のみ）")
    print(f"- 要約元: {md_path.name}")
    if share:
        print(f"- 共有リンク: {share}")
    print("- NotebookLM: 上記 MD を固定ノート「家族会議」へソース追加（ノートは増やさない）")
    print(
        "- インフォ: jarvis_notebooklm_studio_run.py "
        "--notebook-key family_meeting_weekly --artifact infographic "
        "--prompt-file docs/N1_NotebookLM/13_家族会議_週次/Studioプロンプト_家族会議_週次インフォ.md "
        "--confirm-generate --wait-and-save"
    )


def cmd_attach_minutes(args: argparse.Namespace) -> int:
    project_id = extract_project_id(args.genspark_url or args.project_id or "")
    shaped = find_meeting(
        keyword=args.keyword,
        date_from=args.date_from or args.date,
        project_id=project_id or None,
        task_id=args.task_id,
    )
    stamp = date_stamp_from_meeting(shaped, args.date)
    if args.dry_run:
        md_path = resolve_drive_minutes_dir(create=False) / minutes_filename(stamp)
    else:
        md_path = write_minutes_md(shaped, stamp)
    print_summary_block(shaped, md_path)
    if args.print_notion_hint:
        print_notion_hint(md_path, shaped, args.notion_page_id)
    if args.dry_run:
        print(f"- created_at: {shaped.get('created_at') or '—'}")
        state = "あり（本番では上書き）" if md_path.is_file() else "なし（本番では新規）"
        print(f"- dry-run: 書き込みなし。同じ名前のファイル: {state}")
        return 0
    # 作業用コピーも残すと MCP 添付しやすい
    tmp = Path(args.copy_dir).expanduser() / md_path.name
    shutil.copy2(md_path, tmp)
    print(f"- tmp_copy: {tmp}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="家族会議・週次（Genspark→Drive MD）")
    p.add_argument(
        "--attach-minutes",
        action="store_true",
        help="Genspark から議事録 MD を生成し Drive 13_家族会議_週次/議事録/ へ保存",
    )
    p.add_argument("--keyword", default="家族会議", help="search キーワード")
    p.add_argument("--date", default=None, help="YYYY-MM-DD（ファイル名スタンプ／date-from）")
    p.add_argument("--date-from", default=None, help="search --date-from")
    p.add_argument("--task-id", default=None, help="Genspark meeting task id")
    p.add_argument("--project-id", default=None, help="共有 URL の id（project_id）")
    p.add_argument("--genspark-url", default=None, help="SharedMeetingNotes / agents URL")
    p.add_argument("--notion-page-id", default=None, help="案内用（添付は MCP）")
    p.add_argument(
        "--print-notion-hint",
        action="store_true",
        help="Notion MCP 添付手順のヒントを出す",
    )
    p.add_argument("--dry-run", action="store_true", help="ファイルを書かず、選んだ会議と保存先だけ出す")
    p.add_argument("--copy-dir", default=DEFAULT_COPY_DIR, help="作業用コピーの置き場（既定 /tmp）")
    args = p.parse_args(argv)
    if not args.attach_minutes:
        p.print_help()
        return 2
    try:
        return cmd_attach_minutes(args)
    except SettingsError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
