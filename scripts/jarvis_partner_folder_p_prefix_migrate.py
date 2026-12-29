#!/usr/bin/env python3
"""パートナー社フォルダを 101_… → P101_… へ一括移行（既定は dry-run。何も変えない）。

何をする:
  1. パートナー相談フォルダ直下の「3桁_名前」のフォルダを「P＋3桁_名前」へ改名する（000_共通 は対象外）
  2. 連絡先一覧・取込ルート・Dashboard の設定・ルール文書に残る旧フォルダ名を、新しい名前へ置き換える
     （既に P が付いている所は触らない。何度流しても同じ結果になる）

使い方:
  python scripts/jarvis_partner_folder_p_prefix_migrate.py                    # 見るだけ（dry-run）
  python scripts/jarvis_partner_folder_p_prefix_migrate.py --base <フォルダ>  # 場所を指定して見るだけ
  python scripts/jarvis_partner_folder_p_prefix_migrate.py --apply            # 実際に改名・書き込み
  python scripts/jarvis_partner_folder_p_prefix_migrate.py --apply --skip-fs    # 設定の置き換えだけ
  python scripts/jarvis_partner_folder_p_prefix_migrate.py --apply --skip-text  # フォルダの改名だけ

入力（設定。環境変数か .env.jarvis_private。どれも任意）:
  YORITOORI_BASE_PATH   パートナー相談フォルダ。--base があればそちらを優先
  JARVIS_ONEDRIVE_ROOT  OneDrive の同期フォルダの根。上が無い時、この下の従来の場所を見る
                        （これも無ければ $HOME/Library/CloudStorage/OneDrive-個人用）
  JARVIS_STATE_DIR      状態ファイルの置き場（無ければリポ直下の .jarvis_state）

出力:
  改名の対応表・置き換えの件数を画面に出すだけ（取引先名が並ぶので、公開の場所へ貼らない）。
  終了コード: 0＝終わった／1＝改名できない・読み書きできない物があった／2＝フォルダが見つからない。
  改名先と同じ名前が既にあるフォルダは改名せず、その名前は設定の置き換えもしない。
  元に戻す機能は無い。--apply の前に dry-run の表を確かめる。
  画面操作・ログイン・通信は使わない。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from jarvis_personal_config import personal_value  # noqa: E402

PARTNER_BASE_ENV = "YORITOORI_BASE_PATH"
ONEDRIVE_ROOT_ENV = "JARVIS_ONEDRIVE_ROOT"
STATE_DIR_ENV = "JARVIS_STATE_DIR"
PARTNER_BASE_REL = Path("215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談")
LEGACY_DIR_RE = re.compile(r"^(\d{3})_(.+)$")
# AI社員パス（docs/AIエージェントチーム/…/311_…）は置換しない
SKIP_REPLACE_PATH_PART = "AIエージェントチーム"


def path_setting(name: str) -> Path | None:
    """環境変数 → .env.jarvis_private の順に読む。"""
    try:
        raw = personal_value(name).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        raw = (os.environ.get(name) or "").strip()
    return Path(os.path.expandvars(raw)).expanduser() if raw else None


def partner_base() -> Path:
    base = path_setting(PARTNER_BASE_ENV)
    if base:
        return base
    root = path_setting(ONEDRIVE_ROOT_ENV) or Path.home() / "Library/CloudStorage/OneDrive-個人用"
    return root / PARTNER_BASE_REL


def state_dir(repo: Path) -> Path:
    return path_setting(STATE_DIR_ENV) or repo / ".jarvis_state"


def text_targets(base: Path, repo: Path) -> list[Path]:
    """置換対象ファイル（存在するときだけ使う）。base を変えれば、本番の 000_共通 は触らない。"""
    common = base / "000_共通"
    dashboard = repo / "apps" / "jarvis-dashboard"
    rules = repo / ".cursor" / "rules"
    targets = [
        common / "連絡先一覧.yaml",
        common / "連絡先一覧.md",
        common / "line_export_routes.yaml",
        common / "line_export_routes.example.yaml",
        repo / "line_unofficial_poc" / "open_chat_routes.yaml",
        repo / "line_unofficial_poc" / "open_chat_routes.example.yaml",
        repo / "config" / "todoist_projects.yaml",
        repo / "config" / "dashboard_lanes.yaml",
        dashboard / "config" / "partner_contacts.json",
        dashboard / "data" / "folder_links.json",
        dashboard / "data" / "glucon_sources.json",
        state_dir(repo) / "line_export_reminder.json",
        # ルール・ドキュメント（例示の更新）
        rules / "partner-folder-numbering.mdc",
        rules / "jarvis-property-hub-a-series.mdc",
    ]
    # 従来の並び（215_…/C2_…/26_…）の時だけ、215_ 側のルールの写しも直す
    if base.parts[-2:] == PARTNER_BASE_REL.parts[-2:]:
        targets.append(base.parents[1] / ".cursor" / "rules" / "partner-folder-numbering.mdc")
    return targets


def discover_renames(base: Path) -> list[tuple[Path, Path]]:
    """旧 → 新 の (src, dest) 一覧。"""
    out: list[tuple[Path, Path]] = []
    if not base.is_dir():
        return out
    for p in sorted(base.iterdir()):
        if not p.is_dir():
            continue
        m = LEGACY_DIR_RE.match(p.name)
        if not m:
            continue
        # 000_共通・物件ハブ A1_ は対象外（A は正規表現で既に除外）
        if m.group(1) == "000":
            continue
        dest = p.parent / f"P{m.group(1)}_{m.group(2)}"
        out.append((p, dest))
    return out


def discover_migrated(base: Path) -> list[tuple[Path, Path]]:
    """既に P 付きのフォルダから (旧, 新) を逆算する（設定側に残った旧名を直すため）。"""
    if not base.is_dir():
        return []
    return [
        (p.parent / p.name[1:], p)
        for p in sorted(base.iterdir())
        if p.is_dir() and p.name.startswith("P") and LEGACY_DIR_RE.match(p.name[1:])
    ]


def build_replace_map(renames: list[tuple[Path, Path]]) -> dict[str, str]:
    """旧名 → 新名（NFC/NFD 両対応）。

    設定ファイルは NFC、macOS のフォルダ名は NFD になりやすい。
    置換後のフォルダ名は NFC に揃える。
    """
    mapping: dict[str, str] = {}
    for src, dest in renames:
        new = unicodedata.normalize("NFC", dest.name)
        for old in (src.name, unicodedata.normalize("NFC", src.name), unicodedata.normalize("NFD", src.name)):
            mapping[old] = new
    return mapping


def replace_names(text: str, mapping: dict[str, str]) -> tuple[str, int]:
    """旧名を新名へ。長い名前を優先し、英数字の直後（既に P 付き・別の番号の途中）は置換しない。"""
    if not mapping:
        return text, 0
    names = "|".join(re.escape(n) for n in sorted(mapping, key=len, reverse=True))
    return re.subn(rf"(?<![0-9A-Za-z])(?:{names})", lambda m: mapping[m.group(0)], text)


def should_skip_file(path: Path) -> bool:
    return SKIP_REPLACE_PATH_PART in unicodedata.normalize("NFC", str(path))


def apply_text_replacements(path: Path, mapping: dict[str, str], *, dry_run: bool) -> int:
    """ファイル内の旧フォルダ名を新に置換し、置換した数を返す。読み書きの失敗は OSError / ValueError。"""
    if not path.is_file() or should_skip_file(path):
        return 0
    # バイトで読み書きし、改行コードを変えない
    new, count = replace_names(path.read_bytes().decode("utf-8"), mapping)
    if count == 0:
        return 0
    if dry_run:
        print(f"  [dry] text {count}× {path}")
        return count
    path.write_bytes(new.encode("utf-8"))
    print(f"  ✅ text {count}× {path}")
    return count


def rename_dirs(renames: list[tuple[Path, Path]], *, dry_run: bool) -> tuple[int, list[tuple[Path, Path]]]:
    """改名した（dry-run では改名する予定の）件数と、できなかった組を返す。"""
    ok = 0
    failed: list[tuple[Path, Path]] = []
    for src, dest in renames:
        if dry_run:
            print(f"  [dry] mv {src.name} → {dest.name}")
        else:
            try:
                src.rename(dest)
            except OSError as e:
                print(f"  ⚠ 改名できません: {src.name}: {type(e).__name__}", file=sys.stderr)
                failed.append((src, dest))
                continue
            print(f"  ✅ mv {src.name} → {dest.name}")
        ok += 1
    return ok, failed


def patch_night_triage_queue(path: Path, mapping: dict[str, str], *, dry_run: bool) -> int:
    """night_triage/queue.json の folder フィールドのみ（巨大 JSON）。"""
    if not path.is_file():
        return 0
    data = json.loads(path.read_text(encoding="utf-8"))
    count = 0

    def walk(obj: object) -> None:
        nonlocal count
        if isinstance(obj, dict):
            f = obj.get("folder")
            if isinstance(f, str) and f in mapping:
                obj["folder"] = mapping[f]
                count += 1
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(data)
    if count == 0:
        return 0
    if dry_run:
        print(f"  [dry] queue.json folder×{count}")
        return count
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"  ✅ queue.json folder×{count}")
    return count


def main(argv: list[str] | None = None, *, repo: Path = REPO) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="実際に改名・書き込みをする（無ければ見るだけ）")
    ap.add_argument("--skip-fs", action="store_true", help="フォルダの改名をしない")
    ap.add_argument("--skip-text", action="store_true", help="設定の置き換えをしない")
    ap.add_argument("--base", type=Path, help=f"パートナー相談フォルダ（無ければ {PARTNER_BASE_ENV} など）")
    args = ap.parse_args(argv)
    dry = not args.apply
    mode = "DRY-RUN" if dry else "APPLY"
    base = (args.base or partner_base()).expanduser().absolute()

    print(f"📎 partner P-prefix migrate ({mode})")
    print(f"  base: {base}")
    if not base.is_dir():
        print(f"⚠ フォルダがありません。--base か {PARTNER_BASE_ENV} で指定してください", file=sys.stderr)
        return 2

    migrated = discover_migrated(base)
    renames: list[tuple[Path, Path]] = []
    blocked: list[tuple[Path, Path]] = []
    for src, dest in discover_renames(base):
        (blocked if dest.exists() else renames).append((src, dest))
    for src, dest in blocked:
        print(f"  ⚠ skip（改名先が既にある）: {src.name} → {dest.name}", file=sys.stderr)
    if not renames:
        print("  （リネーム対象なし）")
    else:
        print(f"  フォルダ候補: {len(renames)} 件")

    n_fs = 0
    if not args.skip_fs and renames:
        print("— filesystem —")
        n_fs, failed = rename_dirs(renames, dry_run=dry)
        blocked += failed

    n_text = n_err = 0
    # 改名できなかった名前は、設定も旧名のまま残す（実体の無い名前を指さないように）
    kept = {unicodedata.normalize("NFC", src.name) for src, _ in blocked}
    pairs = [(s, d) for s, d in renames + migrated if unicodedata.normalize("NFC", s.name) not in kept]
    mapping = build_replace_map(pairs)
    if not args.skip_text and mapping:
        print("— config / docs text —")
        queue = state_dir(repo) / "night_triage" / "queue.json"
        for path in text_targets(base, repo) + [queue]:
            edit = patch_night_triage_queue if path == queue else apply_text_replacements
            try:
                n_text += edit(path, mapping, dry_run=dry)
            except (OSError, ValueError) as e:  # 文字コード・JSON の崩れも ValueError
                print(f"  ⚠ 読み書きできません: {path}: {type(e).__name__}", file=sys.stderr)
                n_err += 1

    print("— summary —")
    print(f"  dirs: {n_fs}  text_hits: {n_text}  skipped: {len(blocked)}  errors: {n_err}  mode: {mode}")
    if dry:
        print("  本番適用: --apply を付けて再実行")
    return 1 if blocked or n_err else 0


if __name__ == "__main__":
    raise SystemExit(main())
