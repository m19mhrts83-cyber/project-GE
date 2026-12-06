#!/usr/bin/env python3
"""社員フォルダのひな形を、profile と flow.json から作る（社員ビルダー第2弾 2026-12-06）。

作る物: AGENTS.md・CLAUDE.md・TASK.md・PROGRESS.md・README.md・flow.md・flow.json（渡した時）・
        config/・input/・output/・scripts/・tests/・logs/（各 README か .gitkeep）。
AI は呼ばない（テンプレート差し込み）。中身は「下書き」。確定・status の変更は人の了承後。

ガード（既存社員を作り直さない）:
- 既定は --dry-run（何を作るかを見せるだけ）。書くのは --write の時だけ。
- 行き先のフォルダが既にある・registry に同じ id がある → 何も書かずに止める（上書きの選択肢は作らない）。
- registry（agents_registry.yaml）への追記はしない。次の手順として案内する（人が了承してから）。

使い方:
  python scripts/agent_scaffold.py --agent 990 --name 見本係 --room 900_見本室 --flow path/to/flow.json
  python scripts/agent_scaffold.py --agent 990 --name 見本係 --room 900_見本室 --flow path/to/flow.json --write
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_builder_prompt as abp  # noqa: E402
import agent_flow_source_links as afs  # noqa: E402
import agent_profile  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
JST = ZoneInfo("Asia/Tokyo")
SUBDIRS = {
    "config": "項目定義・閾値・YAML 断片。秘密の値は置かない（env の名前だけ）。",
    "input": "入力資料の置き場。外部の正本ならパスのメモだけ置く。",
    "output": "成果物（小さい物）。大きい物は外部の置き場とパスのメモ。",
    "scripts": "この社員専用の薄いラッパ。本線のコードはリポの scripts/ でよい。",
    "tests": "確かめ方（受入条件のチェック）。",
}


class ScaffoldError(RuntimeError):
    pass


def _p(profile: dict[str, Any], key: str, default: str = "") -> str:
    return str(agent_profile.get(profile, key, default))


def render_files(
    *, agent_id: str, name: str, rel_path: str, flow_raw: dict[str, Any] | None, profile: dict[str, Any], today: str
) -> dict[str, str]:
    hub_rel = _p(profile, "paths.agent_hub", abp.HUB_REL)
    report = _p(profile, "chat.channels.report", "#report")
    consult = _p(profile, "chat.channels.consult", "#consult")
    ops = _p(profile, "chat.channels.ops", "#ops")
    chat = _p(profile, "chat.kind", "Slack")
    env_file = _p(profile, "secrets.env_file", ".env")
    flow = None
    mermaid = ""
    steps = ""
    if flow_raw is not None:
        flow = abp.normalize_flow(flow_raw, agent_id=agent_id, flow_rel=f"{hub_rel}/{rel_path}/flow.json")
        mermaid = abp.build_mermaid(flow, with_returns=True)
        steps = "\n".join(
            f"| {n['number']} | {n['title']} | {n['actor']} | {n.get('executor') or '未記入'} | {n.get('implementation') or '未確認'} |"
            for n in flow["nodes"]
        )
    state = "下書き（flow.json は state=draft。確定は人が見てから）" if flow else "下書き（flow.json はまだ無い）"
    head = f"{agent_id} {name}"
    files: dict[str, str] = {}
    files["AGENTS.md"] = (
        "# AGENTS.md（互換エントリ）\n\n"
        "この社員の正本指示は **`CLAUDE.md`**。作業を始めたら **`PROGRESS.md`** を読む。\n\n"
        f"- 最終同期: {today}\n- 正本: ./CLAUDE.md\n- 工程の正本: ./flow.json（図は ./flow.md）\n"
    )
    files["CLAUDE.md"] = f"""# {name}（{agent_id}）— 下書き

**作業を始めたら、まず [`PROGRESS.md`](./PROGRESS.md) を読む**（確定／案／未確認と、人が決めること）。
工程の正本は [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）。直す時は会話で flow.json の差分にする。

- 状態: {state}
- 作り方: `scripts/agent_scaffold.py` で作ったひな形（{today}）。空欄は「未記入」のまま。推測で埋めない

## 1. 役割

- やること: 未記入
- やらないこと: 未記入

## 2. 動き出す合図

- [ ] 人が頼む
- [ ] 時間（スケジュール）: 未記入
- [ ] 何かが届いたら: 未記入
- [ ] 変化・失敗を見回ったら: 未記入

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | 未確認 | |
| 外部連携（API/MCP） | 未確認 | |
| CLI | 未確認 | |
| ブラウザ | 未確認 | |

**秘密**: `{env_file}` に置く（値は MD に書かない。env の名前だけ書く）。
**人が確かめる（必須）**: お金・外に出す・消す。

## 4. 報告先（{chat}）

| 種別 | 行き先 |
|---|---|
| 完了報告 | `{report}`（障害は `{ops}`） |
| 要判断・相談 | `{consult}` |

## 5. 成果物の置き場

- 依頼・完了条件: [`TASK.md`](./TASK.md)／入力 `input/`／成果 `output/`／検証 `tests/`／設定 `config/`／履歴 `logs/`

## 6. 判断の記録

- 事項・AI の案・本人の選択・本人の述べた理由・対象・今回だけ／次回から・期限／取消／改定・実行の番号。
- 実行前に採用済みの基準を読む。読めなければ「読取失敗」と書き、「基準なし」と混同しない。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| {today} | ひな形を作成（agent_scaffold.py） |
"""
    files["TASK.md"] = f"""# TASK — {head}

| 項目 | 値 |
|---|---|
| task_id | 未記入 |
| agent_id | {agent_id} |
| executor | 未記入 |
| status | queued |
| started_at | |
| finished_at | |

## 依頼

未記入

## 完了条件

- [ ] 期待する成果物が `output/`（または記した外部パス）にある
- [ ] `tests/` のチェックを通す
- [ ] 報告先（`{report}`／`{consult}`／`{ops}`）に1行出る

## 引き継ぎ

- 最終更新: {today}
- 完了したこと: ひな形のみ
- 残作業: 役割・合図・権限・報告先を本人と決める／flow.json の未確認を実物で埋める／社員ページの言い換え（flow.json の plain・plain_title）を書く
"""
    unconfirmed = ""
    if flow:
        unk = [n for n in flow["nodes"] if n["actor"] in ("未確認", "")]
        unconfirmed = f"\n- 主体が未確認の工程: {len(unk)} / {len(flow['nodes'])}\n"
    files["PROGRESS.md"] = f"""# {agent_id} PROGRESS

更新: {today}（ひな形を作成。下書き）

## 本人に決めてほしいこと

| # | 決めること | おすすめ |
|---|---|---|
| 1 | 役割（やる事・やらない事） | 未記入 |
| 2 | 動き出す合図 | まず手動で1回 |
| 3 | 報告先 | `{report}`（相談は `{consult}`） |
| 4 | flow.json を確定にしてよいか | 実物で未確認を埋めてから |
| 5 | 社員ページの1文（何をする社員か） | `社員ビルダー/社員ページの見せ方の決まり.md` の型で下書きを出す |

## 状態
{unconfirmed}
- フォルダ: ひな形のみ（実装・定時実行・権限はまだ無い）
"""
    files["README.md"] = f"""# {name}（{agent_id}）— 一目でわかる1枚

| 項目 | 内容 |
|---|---|
| 役割 | 未記入 |
| 合図 | 未記入 |
| 権限の境界 | 読む＝自動可／外に出す・消す・金＝人 |
| 報告 | `{report}` |
| 相談 | `{consult}` |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| 工程 | [flow.json](./flow.json)・図 [flow.md](./flow.md) |
| 入出力 | `input/` · `output/` · `tests/` · `config/` |
"""
    if flow:
        files["flow.md"] = f"""# フロー — {name}（{agent_id}）

- 工程の正本: [`flow.json`](./flow.json)（state: {flow_raw.get('state', 'draft')}）。この図は写し（`agent_builder_prompt.py --mermaid` と同じ）
- 更新: {today}

```mermaid
{mermaid}
```

## ステップ一覧

| # | 工程 | 主体 | 実行者 | 実装 |
|---|---|---|---|---|
{steps}
"""
        files["flow.json"] = json.dumps(flow_raw, ensure_ascii=False, indent=2) + "\n"
    else:
        files["flow.md"] = f"""# フロー — {name}（{agent_id}）素案

flow.json がまだ無い。工程を会話で決めて flow.json にし、`agent_builder_prompt.py --mermaid` の図をここに貼る。

```mermaid
flowchart TD
  T[合図] --> A[未記入]
  A --> R["{report}"]
```
"""
    # 入口に「フローの正」（ダッシュボード／flow.json、FlowForge は参考）を既存社員と同じ形で置く（2026-12-06）
    base = afs.dashboard_base(profile)
    for fname, kind, fn in (
        ("flow.md", "flow", afs.apply_flow_md),
        ("CLAUDE.md", "entry", afs.apply_entry_md),
        ("README.md", "entry", afs.apply_entry_md),
    ):
        block = afs.render_flow_block(agent_id, has_flow_json=flow is not None, base=base, kind=kind)
        files[fname] = fn(files[fname], block)
    for d, why in SUBDIRS.items():
        files[f"{d}/README.md"] = f"# {d}/\n\n{why}\n"
    files["logs/.gitkeep"] = ""
    return files


def _registry_has(agent_id: str, hub: Path) -> bool:
    reg = hub / "agents_registry.yaml"
    if not reg.is_file():
        return False
    data = yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
    return agent_id in {str(k) for k in (data.get("agents") or {})}


def scaffold(
    *, agent_id: str, name: str, room: str, flow_path: Path | None, profile: dict[str, Any],
    hub: Path, write: bool, today: str | None = None,
) -> tuple[Path, dict[str, str]]:
    if not agent_id or not name or not room:
        raise ScaffoldError("--agent・--name・--room は必須")
    if "/" in name or ".." in room or room.startswith("/"):
        raise ScaffoldError("名前・室にパスの記号は使えません")
    rel = f"{room}/{agent_id}_{name}"
    folder = hub / rel
    if folder.exists():
        raise ScaffoldError(f"{folder} は既にあります。触りません（既存社員は差分モードで直す）")
    existing = list(hub.glob(f"*/{agent_id}_*"))
    if existing:
        raise ScaffoldError(f"id {agent_id} のフォルダが既にあります: {existing[0]}。触りません")
    if _registry_has(agent_id, hub):
        raise ScaffoldError(f"registry に id {agent_id} が既にあります。作り直しません")
    flow_raw = None
    if flow_path is not None:
        try:
            flow_raw = json.loads(flow_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ScaffoldError(f"flow.json が読めません: {flow_path}（{e}）") from e
        if flow_raw.get("state") not in (None, "draft"):
            flow_raw = dict(flow_raw, state="draft")  # 新しい社員の工程は必ず下書きから
    files = render_files(
        agent_id=agent_id, name=name, rel_path=rel, flow_raw=flow_raw, profile=profile,
        today=today or datetime.now(JST).strftime("%Y-%m-%d"),
    )
    if write:
        folder.mkdir(parents=True, exist_ok=False)
        for relf, body in files.items():
            dst = folder / relf
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():  # mkdir(exist_ok=False) の後なので起きないが、念のため上書きしない
                raise ScaffoldError(f"{dst} が既にあります")
            dst.write_text(body, encoding="utf-8")
    return folder, files


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", required=True)
    ap.add_argument("--name", required=True, help="社員名（例 見本係）")
    ap.add_argument("--room", required=True, help="室のフォルダ名（例 300_品質・タスク運用管理室）")
    ap.add_argument("--flow", type=Path, help="工程の flow.json（無ければ素案の flow.md だけ）")
    ap.add_argument("--profile", type=Path, help="profile（既定は見本＋あれば config/profile.yaml）")
    ap.add_argument("--hub", type=Path, help="社員の置き場（既定は profile の paths.agent_hub）")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", default=True, help="既定。作る物の一覧だけ")
    g.add_argument("--write", action="store_true", help="書く（既にあれば止まる）")
    args = ap.parse_args()
    try:
        profile = agent_profile.load(args.profile) if args.profile else agent_profile.load(local=True)
        hub = args.hub or (REPO / _p(profile, "paths.agent_hub", abp.HUB_REL))
        folder, files = scaffold(
            agent_id=str(args.agent), name=args.name, room=args.room, flow_path=args.flow,
            profile=profile, hub=hub, write=args.write,
        )
    except (ScaffoldError, abp.FlowError, agent_profile.ProfileError) as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    verb = "作りました" if args.write else "作る予定（--dry-run・まだ書いていない）"
    print(f"{verb}: {folder}")
    for f in files:
        print(f"  {f}")
    if args.write:
        print("次: agents_registry.yaml に id・名前・path・status（設計中）を足す（人の了承後）→ status sync")
    else:
        print("書く時は --write を付ける")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
