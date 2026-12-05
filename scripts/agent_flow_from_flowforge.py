#!/usr/bin/env python3
"""FlowForge（読むだけの保管）のフローを、社員フォルダの flow.json の下書きへ移す。

読むのは既存の scripts/jarvis_flowforge_share_fetch.py（閲覧リンクの API）。FlowForge へは書かない。

使い方:
  # 1) 閲覧リンクから取って移す（config/flowforge_share_urls.json の by_agent_id で引く）
  python scripts/agent_flow_from_flowforge.py --agent 311
  # 2) share_fetch で保存済みの JSON から移す（通信なし）
  python scripts/jarvis_flowforge_share_fetch.py --flow-id flow_… --out /tmp/ff.json
  python scripts/agent_flow_from_flowforge.py --agent 311 --share-json /tmp/ff.json
  # 中身だけ見る
  python scripts/agent_flow_from_flowforge.py --agent 311 --share-json /tmp/ff.json --stdout

移せる物: 題・説明（→ やる事）・道具名（→ 実行者）・きっかけ・親子（サブフロー→レーン）・接続。
移せない物: 主体・入力・出力・成功／失敗・判断・実装状態は FlowForge に欄が無い。
  主体は全部「未確認」、空欄は「未記入」のまま入れ、AI で埋めたふりをしない（設計書 §4）。
  FlowForge の種類 claude は「AI」とは限らない（311 は Python の判定）。元の種類は source_kind に残す。
  接続の種類（retry／next_run）も無いので全部 normal。戻りは人と確かめて付ける。
ガード: 行き先に flow.json があれば何も書かずに止める（上書きの選択肢は作らない）。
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

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
HUB = REPO / "docs" / "AIエージェントチーム"
REG = HUB / "agents_registry.yaml"
JST = ZoneInfo("Asia/Tokyo")
UNFILLED = "未記入"
MAIN_LANE = "main"


class ConvertError(RuntimeError):
    pass


def _data(n: dict[str, Any]) -> dict[str, Any]:
    return n.get("data") or {}


def _order(nodes: list[dict[str, Any]], edges: list[tuple[str, str]]) -> list[str]:
    """start から幅優先でたどる順。たどれない物は元の順で後ろへ。"""
    ids = [str(n["id"]) for n in nodes]
    out: list[str] = []
    nxt: dict[str, list[str]] = {}
    for a, b in edges:
        nxt.setdefault(a, []).append(b)
    starts = [i for i in ids if _data(next(n for n in nodes if str(n["id"]) == i)).get("kind") == "start"]
    queue = list(starts) or ids[:1]
    while queue:
        cur = queue.pop(0)
        if cur in out:
            continue
        out.append(cur)
        queue.extend(x for x in nxt.get(cur, []) if x not in out)
    ends = [i for i in ids if i not in out and _data(next(n for n in nodes if str(n["id"]) == i)).get("kind") == "end"]
    rest = [i for i in ids if i not in out and i not in ends]
    return out + rest + ends


def convert(payload: dict[str, Any], *, agent_id: str, share_id: str = "", fetched_at: str = "") -> dict[str, Any]:
    flow = payload.get("flow") if isinstance(payload, dict) else None
    if not isinstance(flow, dict) or not flow.get("nodes"):
        raise ConvertError("FlowForge の JSON に flow.nodes がありません")
    raw_nodes = [n for n in flow["nodes"] if isinstance(n, dict) and n.get("id")]
    subflows = {str(n["id"]): n for n in raw_nodes if _data(n).get("kind") == "subflow"}
    steps = [n for n in raw_nodes if str(n["id"]) not in subflows]
    parent = {str(n["id"]): str(n.get("parentId") or "") for n in steps}
    children: dict[str, list[str]] = {sid: [i for i, p in parent.items() if p == sid] for sid in subflows}

    raw_edges = [
        (str(e.get("source") or ""), str(e.get("target") or ""))
        for e in (flow.get("edges") or []) if isinstance(e, dict)
    ]
    inner = [(a, b) for a, b in raw_edges if a not in subflows and b not in subflows]

    def entries(sid: str) -> list[str]:
        kids = children.get(sid) or []
        has_in = {b for a, b in inner if b in kids and a in kids}
        has_out = {a for a, b in inner if a in kids and b in kids}
        heads = [k for k in kids if k not in has_in and k in has_out]
        return heads or kids[:1]

    def exits(sid: str) -> list[str]:
        kids = children.get(sid) or []
        has_in = {b for a, b in inner if b in kids and a in kids}
        has_out = {a for a, b in inner if a in kids and b in kids}
        tails = [k for k in kids if k in has_in and k not in has_out]
        return tails or kids[-1:]

    edges: list[tuple[str, str]] = []
    for a, b in raw_edges:
        srcs = exits(a) if a in subflows else [a]
        dsts = entries(b) if b in subflows else [b]
        for s in srcs:
            for d in dsts:
                if s in parent and d in parent and (s, d) not in edges:
                    edges.append((s, d))

    order = _order(steps, edges)
    num = {nid: i for i, nid in enumerate(order, start=1)}
    by_id = {str(n["id"]): n for n in steps}
    connected = {x for e in edges for x in e}

    lanes: list[dict[str, str]] = []
    lane_of: dict[str, str] = {}
    for nid in order:
        p = parent.get(nid) or ""
        lid = p if p in subflows else MAIN_LANE
        lane_of[nid] = lid
        if lid not in [l["id"] for l in lanes]:
            title = (
                str(_data(subflows[lid]).get("title") or lid) if lid in subflows else "起動・入口・報告（サブフローの外）"
            )
            lanes.append({"id": lid, "title": title})

    nodes_out: list[dict[str, Any]] = []
    for nid in order:
        d = _data(by_id[nid])
        kind = str(d.get("kind") or by_id[nid].get("type") or "?")
        sub = str(d.get("subtype") or "")
        desc = str(d.get("description") or "").strip()
        meta = str(d.get("meta") or "").strip()
        process = desc or meta or UNFILLED
        if desc and meta:
            process = f"{desc}\n（FlowForge の補足: {meta}）"
        nodes_out.append(
            {
                "id": f"n{num[nid]:02d}",
                "source_id": f"{agent_id}-FF-{nid}",
                "number": num[nid],
                "lane": lane_of[nid],
                "title": str(d.get("title") or d.get("toolName") or UNFILLED),
                "actor": "未確認",
                "runtime_ai": None,
                "source_kind": f"{kind}/{sub}" if sub else kind,
                "executor": str(d.get("toolName") or "").strip() or UNFILLED,
                "trigger": str(d.get("trigger") or "").strip() or UNFILLED,
                "input": UNFILLED,
                "process": process,
                "output": UNFILLED,
                "screen": UNFILLED,
                "report": UNFILLED,
                "success": UNFILLED,
                "partial": UNFILLED,
                "failure": UNFILLED,
                "decision": UNFILLED,
                "implementation": "未確認",
                "confirmed": "未確認",
                "run_state": "未検証",
                "evidence": f"FlowForge の node {nid} から機械変換（{fetched_at}）。実物（スクリプト・ログ）は未照合",
            }
        )
    id_map = {nid: f"n{num[nid]:02d}" for nid in order}
    edges_out = [
        {"from": id_map[a], "to": id_map[b], "condition": "", "kind": "normal", "status": "未確認"}
        for a, b in edges
    ]
    isolated = [f"工程 {num[n]}「{_data(by_id[n]).get('title', '')}」" for n in order if n not in connected]
    claude_kinds = sum(1 for n in steps if _data(n).get("kind") == "claude")
    unconfirmed = [
        {"id": "FF1", "item": "主体（人／AI／プログラム／外部サービス）は全工程で未確認。FlowForge の種類は source_kind に残しただけ"
         + (f"（種類 claude が {claude_kinds} 件あるが、AI とは限らない）" if claude_kinds else "")},
        {"id": "FF2", "item": "入力・出力・成功／一部／失敗・判断・実装状態は FlowForge に欄が無く未記入。実物を見て埋め、根拠を evidence に書く"},
        {"id": "FF3", "item": "接続の種類は全部 normal で入れた。分かれ道・今回のやり直し・次回の基準は人と確かめて付ける"},
        {"id": "FF4", "item": "接続の条件は FlowForge に無く空。説明文に書かれた分岐（例: OK／NG）は図に反映していない"},
    ]
    if isolated:
        unconfirmed.append({"id": "FF5", "item": "FlowForge で矢印がつながっていない工程: " + "・".join(isolated)})
    return {
        "schema_version": 1,
        "agent_id": agent_id,
        "flow_id": f"{agent_id}-from-flowforge",
        "title": f"{flow.get('name') or agent_id}（FlowForge から移した下書き）",
        "version": f"{fetched_at[:10]} FlowForge からの機械変換（下書き）",
        "reference_date": fetched_at[:10],
        "purpose": str(flow.get("description") or "").strip() or UNFILLED,
        "state": "draft",
        "confirmed_by": "",
        "confirmed_at": "",
        "source": {
            "kind": "flowforge",
            "flow_id": str(flow.get("id") or ""),
            "share_id": share_id,
            "flow_updated_at": str(flow.get("updatedAt") or ""),
            "fetched_at": fetched_at,
            "converter": "scripts/agent_flow_from_flowforge.py",
            "note": "FlowForge は読むだけの保管（2026-12-06 松野さん決定）。直すのはこの flow.json（会話→PR）",
        },
        "runtime_ai_nodes": None,
        "legend": {
            "actor": ["人", "AI", "プログラム", "外部サービス", "未確認"],
            "implementation": ["実装済", "一部", "手動", "未実装(提案)", "未確認"],
            "edge_kind": ["normal", "branch", "retry", "next_run"],
        },
        "lanes": lanes,
        "nodes": nodes_out,
        "edges": edges_out,
        "decided": [],
        "unconfirmed": unconfirmed,
    }


def _share_id_for_agent(agent_id: str) -> str:
    from jarvis_flowforge_share_fetch import SHARE_URLS, share_id_from_url

    data = json.loads(SHARE_URLS.read_text(encoding="utf-8"))
    url = (data.get("by_agent_id") or {}).get(agent_id)
    if not url:
        raise ConvertError(f"{agent_id} の閲覧リンクが {SHARE_URLS.name} の by_agent_id にありません")
    return share_id_from_url(url)


def agent_flow_path(agent_id: str) -> Path:
    reg = yaml.safe_load(REG.read_text(encoding="utf-8")) or {}
    row = (reg.get("agents") or {}).get(agent_id)
    if not row or not row.get("path"):
        raise ConvertError(f"registry に {agent_id} がありません（新しい社員は先に registry へ）")
    return HUB / str(row["path"]) / "flow.json"


def write_guarded(out: Path, data: dict[str, Any]) -> None:
    if out.exists():
        raise ConvertError(f"{out} は既にあります。上書きしません（直すのは会話で flow.json の差分として）")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", required=True, help="社員 id（例 311）")
    ap.add_argument("--share-json", type=Path, help="share_fetch で保存した JSON（無ければ閲覧リンクから取る）")
    ap.add_argument("--share", help="shareId を直接指定")
    ap.add_argument("--out", type=Path, help="書き出し先（既定は registry の社員フォルダ/flow.json）")
    ap.add_argument("--stdout", action="store_true", help="書かずに標準出力へ")
    args = ap.parse_args()
    try:
        aid = str(args.agent)
        share_id = args.share or ""
        if args.share_json:
            payload = json.loads(args.share_json.read_text(encoding="utf-8"))
        else:
            from jarvis_flowforge_share_fetch import DEFAULT_BASE, fetch_share

            share_id = share_id or _share_id_for_agent(aid)
            payload = fetch_share(DEFAULT_BASE, share_id, 30.0)
        fetched = datetime.now(JST).isoformat(timespec="seconds")
        data = convert(payload, agent_id=aid, share_id=share_id, fetched_at=fetched)
        if args.stdout:
            sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            return 0
        out = args.out or agent_flow_path(aid)
        write_guarded(out, data)
        print(f"書きました: {out}（{len(data['nodes'])} 工程・{len(data['edges'])} 接続・主体は全部未確認）")
        return 0
    except ConvertError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
