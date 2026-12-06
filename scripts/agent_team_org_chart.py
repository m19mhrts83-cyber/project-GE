#!/usr/bin/env python3
"""組織図の骨組み（だれが・どの室に・だれの下に）を、今ある正本からプログラムで作る（2026-12-06）。

ダッシュボード /agent-team の「動く組織図」の元データ apps/jarvis-dashboard/data/agentOrg.json を作る。
手で書かない。AI は呼ばない。

  正本                                               ここから取る物
  docs/AIエージェントチーム/<室>/<社員>/（フォルダ）   室と社員の「いる・いない」（フォルダがあれば、いる）
  docs/AIエージェントチーム/agents_registry.yaml       室と社員の名前・大佐（team_lead）
  config/orca_bots.json                               大佐・隊長（担当する室）・スペシャリスト
  config/agent_team_advisors.yaml                     相談役（番頭・ホーク・ジュゲム）

骨組みだけを持つ。社員の段階（6つ: 候補・設計中・製作中・運用確認・運用・停止）・室の停止・ボットの休止は、画面が agentTeam.json から重ねる
（段階が変わっただけでは、このファイルは変わらない）。

  python scripts/agent_team_org_chart.py            # 増減・名前の変更・室の移動がある時だけ書く（無ければ何もしない）
  python scripts/agent_team_org_chart.py --check    # 書かずに、変わるかだけ（変わるなら終了コード 1）
  python scripts/agent_team_org_chart.py --date 2026-12-12   # 増減の記録に付ける日付（既定は今日・日本時間）

増減があった時は、その中身を1行で標準出力と GitHub Actions の出力（line）へ出し、ファイルの changes に残す（新しい順・12件まで）。
動かす所: GitHub Actions agent-team-sync の週次（土曜 07:30 JST）と、手元。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
HUB = ROOT / "docs" / "AIエージェントチーム"
REGISTRY = HUB / "agents_registry.yaml"
ORCA_BOTS = ROOT / "config" / "orca_bots.json"
ADVISORS = ROOT / "config" / "agent_team_advisors.yaml"
OUT = ROOT / "apps" / "jarvis-dashboard" / "data" / "agentOrg.json"
JST = timezone(timedelta(hours=9))
KEEP_CHANGES = 12

ROOM_DIR = re.compile(r"^(\d00)_(.+)$")
MEMBER_DIR = re.compile(r"^(\d{3})_(.+)$")

KIND_WORD = {"room": "室", "member": "社員", "captain": "隊長", "specialist": "スペシャリスト", "advisor": "相談役", "lead": "大佐"}
KIND_ORDER = ["member", "room", "captain", "specialist", "advisor", "lead"]


def scan_folders(hub: Path) -> dict[str, dict[str, Any]]:
    """社員フォルダを数える。{室の番号: {"folder_name": 名前, "members": {社員番号: フォルダの名前}}}。"""
    rooms: dict[str, dict[str, Any]] = {}
    if not hub.is_dir():
        return rooms
    for d in sorted(hub.iterdir()):
        m = ROOM_DIR.match(d.name)
        if not m or not d.is_dir():
            continue
        members: dict[str, str] = {}
        for s in sorted(d.iterdir()):
            sm = MEMBER_DIR.match(s.name)
            # 室の番号（x00）と同じ形のフォルダは社員ではない
            if sm and s.is_dir() and not sm.group(1).endswith("00"):
                members[sm.group(1)] = sm.group(2)
        rooms[m.group(1)] = {"folder_name": m.group(2), "members": members}
    return rooms


def build_org(folders: dict[str, dict[str, Any]], registry: dict, orca: dict, advisors: list[dict]) -> dict:
    """骨組みを作る（何度作っても同じ結果。日付や時刻は入れない）。"""
    reg_depts = {str(k): v for k, v in (registry.get("departments") or {}).items() if isinstance(v, dict)}
    reg_agents = {str(k): v for k, v in (registry.get("agents") or {}).items() if isinstance(v, dict)}
    bots = [b for b in (orca.get("bots") or []) if isinstance(b, dict) and b.get("code")]
    bots.sort(key=lambda b: str(b.get("code")))
    bot_name = lambda b: str(b.get("nickname") or b.get("name") or "")  # noqa: E731
    captains = {str(b.get("room")): b for b in bots if b.get("kind") == "captain" and b.get("room")}

    rooms = []
    seen: set[str] = set()
    for rid in sorted(set(folders) | set(reg_depts)):
        f = folders.get(rid) or {"folder_name": "", "members": {}}
        members = []
        for mid, folder_name in sorted(f["members"].items()):
            seen.add(mid)
            reg = reg_agents.get(mid)
            members.append({"id": mid, "name": str((reg or {}).get("name") or folder_name), "registered": bool(reg)})
        cap = captains.get(rid)
        rooms.append(
            {
                "id": rid,
                "name": str((reg_depts.get(rid) or {}).get("name") or f["folder_name"]),
                "has_folder": rid in folders,
                "captain": {"code": str(cap.get("code")), "name": bot_name(cap)} if cap else None,
                "members": members,
            }
        )

    lead_bot = next((b for b in bots if b.get("kind") == "team_lead"), None)
    tl = registry.get("team_lead") if isinstance(registry.get("team_lead"), dict) else {}
    lead = None
    if lead_bot or tl:
        lead = {
            "code": str((lead_bot or {}).get("code") or tl.get("id") or ""),
            "name": bot_name(lead_bot) if lead_bot else str(tl.get("name") or ""),
            "role": str(tl.get("role") or ""),
        }
    specialists = [{"code": str(b.get("code")), "name": bot_name(b), "area": str(b.get("area") or "")} for b in bots if b.get("kind") == "specialist"]
    advs = [{k: str(a.get(k) or "") for k in ("id", "name", "tool", "role", "tab")} for a in advisors if isinstance(a, dict) and a.get("id")]
    # フォルダと登録の食い違い（画面に小さく出す。直すのは人）
    registry_only = sorted(
        mid for mid, a in reg_agents.items() if mid not in seen
    )
    folder_only = sorted(m["id"] for r in rooms for m in r["members"] if not m["registered"])
    return {
        "generated_by": "scripts/agent_team_org_chart.py",
        "source_note": "社員フォルダ（docs/AIエージェントチーム/<室>/<社員>/）・agents_registry.yaml・config/orca_bots.json・config/agent_team_advisors.yaml から作成。手で書かない。段階の色は画面が agentTeam.json から重ねる",
        "lead": lead,
        "advisors": advs,
        "specialists": specialists,
        "rooms": rooms,
        "mismatch": {"folder_only": folder_only, "registry_only": registry_only},
        "counts": {
            "rooms": len(rooms),
            "members": sum(len(r["members"]) for r in rooms),
            "captains": sum(1 for r in rooms if r["captain"]),
            "specialists": len(specialists),
            "advisors": len(advs),
        },
    }


def roster(org: dict) -> dict[tuple[str, str], dict[str, str]]:
    """増減を比べるための名簿。{(種類, 番号): {"name": 名前, "room": 所属の室}}。"""
    out: dict[tuple[str, str], dict[str, str]] = {}
    for r in org.get("rooms") or []:
        out[("room", r["id"])] = {"name": r.get("name") or "", "room": ""}
        for m in r.get("members") or []:
            out[("member", m["id"])] = {"name": m.get("name") or "", "room": r["id"]}
        if r.get("captain"):
            out[("captain", r["captain"]["code"])] = {"name": r["captain"].get("name") or "", "room": r["id"]}
    for s in org.get("specialists") or []:
        out[("specialist", s["code"])] = {"name": s.get("name") or "", "room": ""}
    for a in org.get("advisors") or []:
        out[("advisor", a["id"])] = {"name": a.get("name") or "", "room": ""}
    if org.get("lead"):
        out[("lead", org["lead"].get("code") or "lead")] = {"name": org["lead"].get("name") or "", "room": ""}
    return out


def diff_roster(prev: dict, cur: dict) -> dict[str, list[dict[str, str]]]:
    """前の骨組みと今の骨組みの差。added・removed・moved（室の移動）・renamed。"""
    a, b = roster(prev), roster(cur)
    order = lambda k: (KIND_ORDER.index(k[0]), k[1])  # noqa: E731
    row = lambda k, v, **extra: {"kind": k[0], "id": k[1], "name": v["name"], **extra}  # noqa: E731
    return {
        "added": [row(k, b[k]) for k in sorted(set(b) - set(a), key=order)],
        "removed": [row(k, a[k]) for k in sorted(set(a) - set(b), key=order)],
        "moved": [row(k, b[k], **{"from": a[k]["room"], "to": b[k]["room"]}) for k in sorted(set(a) & set(b), key=order) if a[k]["room"] != b[k]["room"]],
        "renamed": [row(k, b[k], **{"from": a[k]["name"]}) for k in sorted(set(a) & set(b), key=order) if a[k]["name"] != b[k]["name"]],
    }


def _label(r: dict[str, str]) -> str:
    # 相談役の id（banto など）は名前だけ。番号のある物は「番号 名前」
    return r["name"] if r["kind"] == "advisor" else f"{r['id']} {r['name']}".strip()


def change_line(d: dict[str, list[dict[str, str]]]) -> str:
    """増減の1行（PR・コミット・画面にそのまま出す）。変化が無ければ空。"""
    parts: list[str] = []
    for kind in KIND_ORDER:
        add = [r for r in d["added"] if r["kind"] == kind]
        rem = [r for r in d["removed"] if r["kind"] == kind]
        seg = []
        if add:
            seg.append(f"+{len(add)}（{'・'.join(_label(r) for r in add)}）")
        if rem:
            seg.append(f"−{len(rem)}（{'・'.join(_label(r) for r in rem)}）")
        if seg:
            parts.append(f"{KIND_WORD[kind]} {'／'.join(seg)}")
    if d["moved"]:
        parts.append("移動 " + "・".join(f"{_label(r)}（{r['from'] or '—'}→{r['to'] or '—'}）" for r in d["moved"]))
    if d["renamed"]:
        parts.append("名前の変更 " + "・".join(f"{r['id']} {r['from']}→{r['name']}" for r in d["renamed"]))
    return "組織図の増減: " + "／".join(parts) if parts else ""


def has_change(d: dict[str, list]) -> bool:
    return any(d[k] for k in ("added", "removed", "moved", "renamed"))


def render(org: dict, changes: list[dict]) -> str:
    return json.dumps({**org, "changes": changes[:KEEP_CHANGES]}, ensure_ascii=False, indent=2) + "\n"


def load_sources() -> tuple[dict, dict, dict, list[dict]]:
    registry = yaml.safe_load(REGISTRY.read_text(encoding="utf-8")) or {}
    try:
        orca = json.loads(ORCA_BOTS.read_text(encoding="utf-8")) if ORCA_BOTS.is_file() else {}
    except json.JSONDecodeError:
        # 読めない時に「ボットが全員いなくなった」と書かないよう、止める
        raise SystemExit(f"{ORCA_BOTS.relative_to(ROOT)} が読めません（JSON の形が壊れています）。組織図は書き換えません。")
    adv = (yaml.safe_load(ADVISORS.read_text(encoding="utf-8")) or {}).get("advisors") or [] if ADVISORS.is_file() else []
    return scan_folders(HUB), registry, orca if isinstance(orca, dict) else {}, adv


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="書かずに、変わるかだけ確かめる（変わるなら終了コード 1）")
    ap.add_argument("--date", default="", help="増減の記録に付ける日付 YYYY-MM-DD（既定は今日・日本時間）")
    args = ap.parse_args()

    folders, registry, orca, advisors = load_sources()
    if not folders:
        print("社員フォルダが1つも読めません。組織図は書き換えません。", file=sys.stderr)
        return 2
    org = build_org(folders, registry, orca, advisors)

    prev: dict | None = None
    if OUT.is_file():
        try:
            prev = json.loads(OUT.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            prev = None
    changes = list((prev or {}).get("changes") or [])
    first = prev is None
    d = diff_roster(prev or {}, org) if not first else {"added": [], "removed": [], "moved": [], "renamed": []}
    line = change_line(d)

    # フォルダと登録の食い違いの一覧だけが変わった時も書き直す（増減の行は出さない）
    if not first and not has_change(d) and (prev or {}).get("mismatch") == org["mismatch"]:
        print("増減なし（組織図は書き換えません）")
        return 0
    if args.check:
        print(line or "組織図の骨組みがまだありません（python scripts/agent_team_org_chart.py）")
        return 1
    if line:
        day = args.date or datetime.now(JST).strftime("%Y-%m-%d")
        changes.insert(0, {"date": day, "line": line, **d})
    OUT.write_text(render(org, changes), encoding="utf-8")
    print(line or f"組織図の骨組みを作りました（{org['counts']['rooms']} 室・社員 {org['counts']['members']} 人）")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out and line:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"line={line}\n")
    gh_sum = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh_sum and line:
        with open(gh_sum, "a", encoding="utf-8") as f:
            f.write(f"- {line}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
