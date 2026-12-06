#!/usr/bin/env python3
"""社員ビルダーのデモ画面（ログイン無し・見本データだけ）用のデータを作る（2026-12-06）。

見本チーム（架空。docs/AIエージェントチーム/社員ビルダー/見本チーム/）の登記簿と flow.json から、
本物と同じ生成器（scripts/agent_builder_prompt.py の build_payload）で画面用の写しを作る。
AI は呼ばない。本物の社員・判断ログ・リポの URL は使わない（デモに混ぜない）。

  python scripts/agent_builder_demo.py            # apps/jarvis-dashboard/demo/data/ を作り直す
  python scripts/agent_builder_demo.py --check    # 比べるだけ（ずれていたら終了コード 1）
  python scripts/agent_builder_demo.py --hub <自分の見本チームのフォルダ>   # 別の見本から作る（配布先で試す時）

画面: apps/jarvis-dashboard を AGENT_BUILDER_DEMO=1 でビルドすると、/agent-team だけのデモになる（next.config.js）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_builder_prompt as abp  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
# このリポでは見本チーム→ダッシュボードの demo/data。配布用の入れ物（scripts/agent_builder_starter.py で作る）では
# 自分のチーム docs/AIエージェントチーム → apps/agent-builder/demo/data（あるほうを使う）
_SAMPLE = REPO / "docs" / "AIエージェントチーム" / "社員ビルダー" / "見本チーム"
SAMPLE_HUB = _SAMPLE if _SAMPLE.is_dir() else REPO / "docs" / "AIエージェントチーム"
_DASH = REPO / "apps" / "jarvis-dashboard"
OUT = (_DASH if _DASH.is_dir() else REPO / "apps" / "agent-builder") / "demo" / "data"
NO_DECISIONS = REPO / "config" / "__demo_no_decisions__.json"  # 存在しない置き場（本物の判断ログを読まない）

# 生成器の文に入っている、この家だけの呼び名を一般の言葉にする（デモで見せる文だけ）
GENERIC_WORDS = (
    ("（チャッピーなど）", "（ChatGPT など）"),
    ("チャッピー（ChatGPT／Codex）", "ChatGPT など別の AI"),
    ("Claude Code（大佐か隊長のチャット）", "Claude Code（まとめ役か隊長のチャット）"),
    ("Orca の工兵として動く時", "複数の AI に振り分けて動く時"),
    # 残りの呼び名（依頼の宛先など）はまとめて一般の言葉に
    ("チャッピー", "ChatGPT"),
    ("大佐", "まとめ役"),
)

HEADER = (
    "// 生成物（手で直さない）: python scripts/agent_builder_demo.py\n"
    "// 正本は docs/AIエージェントチーム/社員ビルダー/見本チーム/（架空の見本）。\n"
)


def demo_profile(owner: str) -> dict[str, str]:
    vals = abp.flatten_profile(abp.load_profile(abp.PROFILE_EXAMPLE))
    vals["owner.display_name"] = owner
    # リポの場所は出さない（デモに本物のアカウント名を載せない）
    vals["repo.web_base"] = ""
    vals["repo.raw_base"] = ""
    return vals


def _rel(hub: Path) -> str:
    try:
        return hub.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return hub.name


def build(hub: Path) -> dict[str, str]:
    reg_path = hub / "agents_registry.yaml"
    if not reg_path.is_file():
        raise OSError(f"登記簿がありません: {reg_path}")
    reg = yaml.safe_load(reg_path.read_text(encoding="utf-8")) or {}
    owner = str((reg.get("owner") or {}).get("display_name") or "オーナー")
    vals = demo_profile(owner)
    hub_rel = _rel(hub)
    agents_reg: dict[str, Any] = {str(k): v for k, v in (reg.get("agents") or {}).items()}
    reg["agents"] = agents_reg
    depts_reg: dict[str, Any] = {str(k): v for k, v in (reg.get("departments") or {}).items()}

    # 本物の判断ログの写しを読まないよう、置き場を差し替えてから作る
    orig_decisions = abp.DECISIONS_COPY
    abp.DECISIONS_COPY = NO_DECISIONS
    try:
        files: dict[str, str] = {}
        ids: list[str] = []
        for aid in sorted(agents_reg, key=str):
            payload = abp.build_payload(aid, reg, vals, hub)
            if payload is None:
                continue
            row = agents_reg[aid]
            payload["flow"]["flow_json_path"] = f"{hub_rel}/{row['path']}/flow.json"
            payload["links"] = {}
            if payload.get("prompts"):
                # いけともさんの原文の型は使わない（デモは自作の文だけ。画面がサーバーへ取りに行かない）
                payload["prompts"]["iketomo"] = None
                payload["prompts"]["summaries"].pop("own_iketomo", None)
            ids.append(aid)
            body = json.dumps(payload, ensure_ascii=False, indent=1) + "\n"
            for a, b in GENERIC_WORDS:
                body = body.replace(a, b)
            files[f"flows/{aid}.json"] = body
    finally:
        abp.DECISIONS_COPY = orig_decisions

    lines = [HEADER, 'import type { AgentFlowPayload } from "@/lib/agentFlow";']
    for aid in ids:
        lines.append(f'import f{aid} from "./flows/{aid}.json";')
    lines += ["", "export const DEMO_FLOWS: Record<string, AgentFlowPayload> = {"]
    lines += [f'  "{aid}": f{aid} as unknown as AgentFlowPayload,' for aid in ids]
    lines += ["};", ""]
    files["flows.ts"] = "\n".join(lines)

    agents = []
    for aid in sorted(agents_reg, key=str):
        row = agents_reg[aid]
        did = str(row["path"]).split("/")[0].split("_")[0]
        dept = depts_reg.get(did) or {}
        agents.append({
            "id": aid,
            "name": str(row.get("name") or ""),
            "path": f"{hub_rel}/{row['path']}",
            "department_id": did,
            "department_name": str(dept.get("name") or ""),
            "status": abp.base_status(row.get("status")),
            "report": str(row.get("report") or ""),
            "trigger": str(row.get("trigger") or ""),
            "schedule": str(row.get("schedule") or ""),
            "note": str(row.get("note") or ""),
        })
    team = {
        "generated_by": "scripts/agent_builder_demo.py",
        "source_note": "架空の見本チーム。実在の人・会社・物件・金額・連絡先は入れていない",
        "owner": owner,
        # 見本（架空）のチームか。画面の頭に「デモ・架空の見本」と出すかどうか
        "sample": bool(reg.get("sample")),
        "updated": str(reg.get("updated") or ""),
        "departments": [
            {"id": did, "name": str(d.get("name") or ""), "status": str(d.get("status") or ""), "moved_to": str(d.get("moved_to") or "")}
            for did, d in sorted(depts_reg.items())
        ],
        "agents": agents,
    }
    files["team.json"] = json.dumps(team, ensure_ascii=False, indent=1) + "\n"

    lead = reg.get("team_lead") or None
    rooms = []
    for did, d in sorted(depts_reg.items()):
        cap = d.get("lead") or {}
        rooms.append({
            "id": did,
            "name": str(d.get("name") or ""),
            "has_folder": (hub / str(d.get("path") or "")).is_dir(),
            "captain": {"code": did, "name": str(cap.get("name"))} if cap and cap.get("kind") != "pending" else None,
            "members": [
                {"id": a["id"], "name": a["name"], "registered": True} for a in agents if a["department_id"] == did
            ],
        })
    advisors = [{k: str(a.get(k) or "") for k in ("id", "name", "tool", "role", "tab")} for a in (reg.get("advisors") or [])]
    specialists = [{k: str(s.get(k) or "") for k in ("code", "name", "area")} for s in (reg.get("specialists") or [])]
    org = {
        "generated_by": "scripts/agent_builder_demo.py",
        "source_note": "見本チームの登記簿から作成（架空）",
        "lead": {"code": str(lead.get("id") or ""), "name": str(lead.get("name") or ""), "role": str(lead.get("role") or "")} if lead else None,
        "advisors": advisors,
        "specialists": specialists,
        "rooms": rooms,
        "mismatch": {"folder_only": [], "registry_only": []},
        "counts": {
            "rooms": len(rooms),
            "members": len(agents),
            "captains": sum(1 for r in rooms if r["captain"]),
            "specialists": len(specialists),
            "advisors": len(advisors),
        },
        "changes": [],
    }
    files["org.json"] = json.dumps(org, ensure_ascii=False, indent=1) + "\n"
    files["ledger.json"] = json.dumps(build_ledger(hub, reg, org, team), ensure_ascii=False, indent=1) + "\n"
    return files


def build_ledger(hub: Path, reg: dict[str, Any], org: dict[str, Any], team: dict[str, Any]) -> dict[str, Any] | None:
    """室の台帳・年代記（本物と同じ scripts/agent_team_room_ledger.py の build）。段階の変化は登記簿の history から。
    その部品が無い所（配る入れ物）では null（画面は台帳と年代記を出さない）。"""
    try:
        import agent_team_room_ledger as led  # noqa: PLC0415
    except ImportError:
        return None
    flows = led.scan_flows(hub)
    changes = {"weeks": reg.get("history") or []}
    member_room = {a["id"]: a["department_id"] for a in team["agents"]}
    data = led.build(flows, changes, org, team, member_room, {}, set(), pr_lookup=lambda _p, _c: "", repo="")
    data["generated_by"] = "scripts/agent_builder_demo.py（scripts/agent_team_room_ledger.py の build）"
    lead = (org.get("lead") or {}).get("name") or ""
    for room in data["rooms"]:
        # 隊長のいない室を見る人の言い方（この家の「大佐」を見本のまとめ役に）
        room["watcher"] = room["watcher"].replace(f"大佐 {lead}", lead).replace("大佐", "まとめ役")
    return data


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hub", type=Path, default=SAMPLE_HUB, help="見本チームのフォルダ（agents_registry.yaml がある所）")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="比べるだけ")
    args = ap.parse_args()
    try:
        files = build(args.hub)
    except (abp.FlowError, OSError, KeyError) as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    out: Path = args.out
    existing = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()} if out.is_dir() else set()
    stale = sorted(existing - set(files))
    if args.check:
        same = not stale and all((out / k).is_file() and (out / k).read_text(encoding="utf-8") == v for k, v in files.items())
        print(("  ✓" if same else "  ✗") + " デモのデータは見本チームと" + ("一致" if same else "ずれています → python scripts/agent_builder_demo.py"))
        return 0 if same else 1
    for k, v in files.items():
        p = out / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v, encoding="utf-8")
    for k in stale:
        (out / k).unlink()
    print(f"  デモのデータ: {out.relative_to(REPO) if out.is_relative_to(REPO) else out}（{len(files)} ファイル）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
