#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AIエージェントチーム — Drive「★AIエージェントチーム」へ文書・成果物・ルールを写す（片方向）。

  ~/selenium_env/venv/bin/python scripts/jarvis_agent_team_drive_sync.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_agent_team_drive_sync.py

正本は git（docs/AIエージェントチーム/・.cursor/rules/・config/）。Drive は閲覧用の写し。
- ハブ直下の入口4文書はDrive直下、番号付き設計MDは `90_ハブ文書/`
- 社員フォルダ: 直下の文書（CLAUDE／AGENTS／README／TASK／PROGRESS／flow など）と
  docs/・output/・tests/・config/ の文書。input/・logs/・scripts/ は写さない
- ルール: Drive 直下 91_ルール/（家ルール例・Cursor ルール・チーム設定・運用コマンド一覧）
- 内容が同じファイルは書かない。Drive にしか無いファイル（outbox/ など）は消さない
- 秘密っぽい名前（env／secret／token／credential）・非公開リポ側の *.private.*・大きいファイル（20MB 超）は写さない
- 同期衝突の「名前 2.md」等を見つけたら #ops に知らせる（消さない）。`_競合退避/` に移した物は数えない。
  0件に戻った時は一度だけ🟢を出す（KPI の赤のカードが閉じるように・2026-12-23 アイテム589）
- 衝突を作らない書き方（2026-12-21、アイテム571）: 同じ中身なら書かない・Drive 側が読めなければ
  上書きしない・その場で書く（消して作り直さない）・日時を古く戻さない・書き手は同時に1つ
  （status_sync と共通のロック）・子ワークツリーからは書かない（古い版で上書きしないため。
  どうしても写す時は AGENT_HUB_DRIVE_ALLOW_WORKTREE=1）

repo は書き換えないので launchd の日次実行に使える（install_agent_team_drive_sync_launchd.sh）。
状態マーカー・ボードは jarvis_agent_team_status_sync.py 側が写す。
"""
from __future__ import annotations

import argparse
import filecmp
import json
import re
import os
import subprocess
import sys
from pathlib import Path

import yaml

from jarvis_cloud_file import (  # noqa: E402 — import 時に Drive 読み込みを有効化
    CloudWriterLock,
    is_linked_worktree,
    sync_file_cloud,
    write_text_cloud,
)

REPO = Path(__file__).resolve().parents[1]
HUB = REPO / "docs" / "AIエージェントチーム"
REG = HUB / "agents_registry.yaml"
# 写し先は config/profile.yaml の paths.agent_hub_drive（Git に入れない）か env AGENT_HUB_DRIVE。直書きしない（2026-12-06）
import agent_profile  # noqa: E402

DRIVE_HUB = agent_profile.expand_path(
    os.environ.get("AGENT_HUB_DRIVE") or agent_profile.get(agent_profile.load(local=True), "paths.agent_hub_drive")
)
RULES_DIR = Path("91_ルール")
LOG = "📎 agent_team drive sync"

DOC_EXT = {".md", ".html", ".csv", ".txt", ".pdf", ".png", ".jpg", ".jpeg", ".svg", ".mmd", ".yaml", ".yml"}
AGENT_SUBDIRS = ("docs", "output", "tests", "config")
HUB_ROOT_KEEP = {"00_このフォルダ.md", "00_チーム索引.md", "CLAUDE.md", "AGENTS.md"}
# Drive 直下の CLAUDE／AGENTS は Drive 用の入口（正本は git と案内する）を写す
DRIVE_ENTRY_SRC = {"CLAUDE.md": "_drive/CLAUDE.md", "AGENTS.md": "_drive/AGENTS.md"}
SECRET_NAME_RE = re.compile(r"(^\.env|env\.|secret|token|credential|password)", re.I)
MAX_BYTES = 20 * 1024 * 1024

# Drive 91_ルール/ に写すもの（repo 相対 → Drive 内の置き場）
RULE_FILES = {
    "config/claude_code_home_CLAUDE.example.md": "家ルール_Claude_Code.md",
    "config/codex_home_AGENTS.example.md": "家ルール_Codex.md",
    "config/agent_team_permissions.yaml": "config/agent_team_permissions.yaml",
    "config/agent_team_ops.yaml": "config/agent_team_ops.yaml",
    "config/agent_team_genres.yaml": "config/agent_team_genres.yaml",
    "config/slack_ai_team_hub.yaml": "config/slack_ai_team_hub.yaml",
    "docs/運用コマンド一覧.md": "運用コマンド一覧.md",
}
RULE_GLOBS = {".cursor/rules": ("*.mdc", "Cursorルール")}


def wanted(path: Path) -> bool:
    if path.suffix.lower() not in DOC_EXT:
        return False
    if SECRET_NAME_RE.search(path.name):
        return False
    # 非公開リポ側のファイル（*.private.*。受講者向け資料の原文など）は Drive にも写さない（2026-12-06）
    if ".private." in path.name:
        return False
    try:
        return path.stat().st_size <= MAX_BYTES
    except OSError:
        return False


def copy_if_changed(src: Path, dst: Path, *, dry: bool, stats: dict[str, int]) -> None:
    if dry:
        try:
            same = dst.is_file() and filecmp.cmp(src, dst, shallow=False)
        except OSError:
            same = False
        if same:
            stats["same"] += 1
        else:
            stats["copied"] += 1
            print(f"# dry-run copy {src.relative_to(REPO)} → {dst.relative_to(DRIVE_HUB)}")
        return
    # Drive 側が読めない時は上書きしない（以前は比べずに上書きし、同名衝突「名前 2.md」の元になった）
    r = sync_file_cloud(src, dst)
    key = {"same": "same", "written": "copied"}.get(r, "failed")
    stats[key] = stats.get(key, 0) + 1


def agent_files(folder: Path) -> list[Path]:
    files = [p for p in folder.iterdir() if p.is_file() and wanted(p)]
    for sub in AGENT_SUBDIRS:
        d = folder / sub
        if d.is_dir():
            files += [p for p in d.rglob("*") if p.is_file() and wanted(p)]
    return files



# Drive の同期衝突で生まれる「名前 2.md」「名前 7.yaml」など（2026-10-24 に 38 件たまっていた）
CONFLICT_RE = re.compile(r" \d+\.(md|mdc|yaml|yml|json|txt)$")
# 片付けで写しを移す先（各フォルダ直下。消さずに残す）。ここにある物は数えない（2026-12-21）
CONFLICT_PARK = "_競合退避"


def find_conflicts(root: Path) -> list[Path]:
    return sorted(
        p
        for p in root.rglob("*")
        if p.is_file() and CONFLICT_RE.search(p.name) and CONFLICT_PARK not in p.relative_to(root).parts
    )


# 前回の件数（0件に戻った時に一度だけ🟢を出すため。Git に入らない .jarvis_state/）
CONFLICT_STATE = REPO / ".jarvis_state" / "agent_hub_drive_conflicts.json"
CONFLICT_HEAD = "【ops】Drive ★AIエージェントチーム 競合ファイル"


def _post_ops(text: str) -> bool:
    try:
        r = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "jarvis_slack_webhook_post.py"), "--channel", "ops", "--agent", "000", "--text", text],
            check=False,
            timeout=60,
        )
        return r.returncode == 0
    except Exception as e:  # 通知失敗で同期自体は落とさない
        print(f"{LOG}: #ops 通知失敗: {e}", file=sys.stderr)
        return False


def _last_count() -> int | None:
    try:
        return int(json.loads(CONFLICT_STATE.read_text(encoding="utf-8")).get("count"))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _save_count(n: int) -> None:
    try:
        CONFLICT_STATE.parent.mkdir(parents=True, exist_ok=True)
        CONFLICT_STATE.write_text(json.dumps({"count": n}, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        print(f"{LOG}: 件数の記録に失敗: {e}", file=sys.stderr)


def conflict_message(rels: list[str]) -> str:
    """#ops の文面。判定の行を明示する（【ops】だけだと 0件でも🔴と推定されるため）。
    見出しの件数は KPI /kpi/red の鍵から外れる（jarvis_red_streaks.norm_head）ので、🔴と🟢が同じ信号になる。"""
    if not rels:
        return f"{CONFLICT_HEAD} 0 件\n判定: 🟢 回っています — 競合の写しは残っていません（_競合退避/ は数えない）"
    return (
        f"{CONFLICT_HEAD} {len(rels)} 件\n判定: 🔴 要対応\n"
        + "\n".join(f"・{r}" for r in rels[:8])
        + ("\n…" if len(rels) > 8 else "")
        + "\n正は git。重複側を消して統合を（Miss Lemon／Jarvis に依頼可）"
    )


def report_conflicts(conflicts: list[Path], *, dry: bool) -> None:
    """競合ファイルがあれば一覧を出し、#ops へ短く知らせる（統合・削除はしない）。
    0件に戻った時は一度だけ🟢を出す（赤のカードが閉じるように・2026-12-23 アイテム589）。
    前回の件数が分からない時（初回）も、0件なら一度だけ🟢を出す。"""
    rels = [str(p.relative_to(DRIVE_HUB)) for p in conflicts]
    prev = _last_count()
    if not rels:
        if prev == 0:
            return
        print(f"{LOG}: Drive 競合ファイル 0 件（前回 {prev if prev is not None else '不明'}）", file=sys.stderr)
        if not dry and _post_ops(conflict_message([])):
            _save_count(0)
        return
    print(f"{LOG}: ⚠️ Drive 競合ファイル {len(rels)} 件", file=sys.stderr)
    for r in rels[:20]:
        print(f"  - {r}", file=sys.stderr)
    if dry:
        return
    _post_ops(conflict_message(rels))
    _save_count(len(rels))

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if DRIVE_HUB is None:
        print(f"{LOG}: 写し先が未設定（config/profile.yaml の paths.agent_hub_drive）。何もしません", file=sys.stderr)
        return 0
    if not DRIVE_HUB.is_dir():
        print(f"{LOG}: Drive が見つからない（Google Drive 未起動？）: {DRIVE_HUB}", file=sys.stderr)
        return 1

    if not args.dry_run and is_linked_worktree(REPO) and os.environ.get("AGENT_HUB_DRIVE_ALLOW_WORKTREE") != "1":
        print(f"{LOG}: 子ワークツリー（{REPO}）からは Drive に写しません（古い版で上書きしないため。写しは ~/git-repos の main から）", file=sys.stderr)
        return 0
    lock = CloudWriterLock("agent_hub_drive")
    if not args.dry_run and not lock.acquire():
        print(f"{LOG}: ほかの写し処理が動いているので今回は写しません（{lock.path}）", file=sys.stderr)
        return 0
    try:
        return _sync(args)
    finally:
        lock.release()


def _sync(args: argparse.Namespace) -> int:
    stats = {"copied": 0, "same": 0}
    agents = (yaml.safe_load(REG.read_text(encoding="utf-8")) or {}).get("agents") or {}
    for aid, a in sorted(agents.items(), key=lambda x: str(x[0])):
        rel = Path(str(a.get("path") or ""))
        folder = HUB / rel
        if not rel.parts or not folder.is_dir():
            continue
        for src in agent_files(folder):
            copy_if_changed(src, DRIVE_HUB / src.relative_to(HUB), dry=args.dry_run, stats=stats)

    # 状態同期を実行しない日でも、ハブの設計・運用文書の写しを更新する。
    # 旧配置の削除は行わない（整理は status_sync 側の明示作業に任せる）。
    for src in sorted(HUB.glob("*.md")):
        dst = (
            DRIVE_HUB / src.name
            if src.name in HUB_ROOT_KEEP
            else DRIVE_HUB / "90_ハブ文書" / src.name
        )
        override = HUB / DRIVE_ENTRY_SRC.get(src.name, "")
        if src.name in DRIVE_ENTRY_SRC and override.is_file():
            src = override
        copy_if_changed(src, dst, dry=args.dry_run, stats=stats)

    for src_rel, dst_rel in RULE_FILES.items():
        src = REPO / src_rel
        if src.is_file():
            copy_if_changed(src, DRIVE_HUB / RULES_DIR / dst_rel, dry=args.dry_run, stats=stats)
    for src_dir, (pattern, dst_sub) in RULE_GLOBS.items():
        for src in sorted((REPO / src_dir).glob(pattern)):
            if not SECRET_NAME_RE.search(src.name) and src.stat().st_size <= MAX_BYTES:
                copy_if_changed(src, DRIVE_HUB / RULES_DIR / dst_sub / src.name, dry=args.dry_run, stats=stats)

    guide = DRIVE_HUB / RULES_DIR / "00_このフォルダ.md"
    text = (
        "# 91_ルール（Drive）\n\n"
        "閲覧用の写し。正本は git（`config/`・`.cursor/rules/`・`docs/運用コマンド一覧.md`）。"
        "ここを直しても git には戻らない。写しは `scripts/jarvis_agent_team_drive_sync.py`（毎日 6:10）。\n\n"
        "- `家ルール_Claude_Code.md` … Mac の `~/.claude/CLAUDE.md` の元\n"
        "- `家ルール_Codex.md` … Codex 用の同型\n"
        "- `Cursorルール/` … Jarvis（Cursor）が読む `.mdc`\n"
        "- `config/` … 権限・合図・Slack ハブ設定\n"
        "- `運用コマンド一覧.md` … 各仕組みの起動・停止コマンド\n"
    )
    if not args.dry_run:
        write_text_cloud(guide, text)

    print(f"{LOG}: copied={stats['copied']} unchanged={stats['same']} failed={stats.get('failed', 0)} → {DRIVE_HUB}")
    report_conflicts(find_conflicts(DRIVE_HUB), dry=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
