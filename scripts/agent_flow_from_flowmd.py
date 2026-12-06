#!/usr/bin/env python3
"""社員フォルダの flow.md にある Mermaid 図から flow.json の下書きを作る（社員ビルダー第2弾 2026-12-06）。

FlowForge のリンクが無い社員向け。AI は呼ばない（文字の機械変換）。
- 工程・接続・条件・サブグラフ（→ レーン）は図から移す。
- 主体は図の記載（「01 プログラム｜…」・👤🤖⚙️☁️）に根拠がある時だけ入れる（evidence は flow.md の行）。
  混ざり（👤🤖・AI＋人間）は決めない。図に無い工程は CLAUDE.md・scripts の根拠で埋める
  （agent_flow_from_flowforge.fill_actors_from_docs と同じ規則）。根拠が無ければ未確認。
- 状態は必ず draft。行き先に flow.json があれば何も書かずに止める（上書きしない）。

使い方:
  python scripts/agent_flow_from_flowmd.py --agent 116 --stdout
  python scripts/agent_flow_from_flowmd.py --agent 116          # 書く（既にあれば止まる）
  python scripts/agent_flow_from_flowmd.py --all --dry-run      # FlowForge の無い社員を全部（一覧だけ）
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_flow_from_flowforge as ff  # noqa: E402

REPO = ff.REPO
HUB = ff.HUB
REG = ff.REG
JST = ff.JST
UNFILLED = ff.UNFILLED
MAIN_LANE = ff.MAIN_LANE

SHAPES = [
    (r'\[\["(.*?)"\]\]', "subroutine"), (r"\[\[(.*?)\]\]", "subroutine"),
    (r'\(\("(.*?)"\)\)', "circle"), (r"\(\((.*?)\)\)", "circle"),
    (r'\[\("(.*?)"\)\]', "db"), (r"\[\((.*?)\)\]", "db"),
    (r'\(\["(.*?)"\]\)', "stadium"), (r"\(\[(.*?)\]\)", "stadium"),
    (r'\["(.*?)"\]', "box"), (r"\[(.*?)\]", "box"),
    (r'\{\{"(.*?)"\}\}', "hex"), (r"\{\{(.*?)\}\}", "hex"),
    (r'\{"(.*?)"\}', "diamond"), (r"\{(.*?)\}", "diamond"),
    (r'\("(.*?)"\)', "round"), (r"\((.*?)\)", "round"),
    (r'>"(.*?)"\]', "flag"), (r">(.*?)\]", "flag"),
]
NODE_RE = re.compile(r"\s*([A-Za-z_][\w]*)(" + "|".join(f"(?:{p})" for p, _ in SHAPES).replace("(.*?)", "(?:.*?)") + r")?")
ARROW_RE = re.compile(r"\s*(-\.+->|-\.+-|==+>|--+>|---+|--\s+[^-|>]+?\s+-->)\s*(?:\|([^|]*)\|)?")
SKIP_LINE_RE = re.compile(r"^\s*(flowchart|graph|classDef|class\s|style\s|linkStyle|click\s|%%|direction\s)")
SUBGRAPH_RE = re.compile(r'^\s*subgraph\s+([A-Za-z_][\w]*)?\s*(?:\[\s*"?(.*?)"?\s*\])?\s*(.*)$')
EMOJI_ACTOR = {"👤": "人", "🤖": "AI", "⚙️": "プログラム", "⚙": "プログラム", "☁️": "外部サービス", "☁": "外部サービス"}
LABEL_ACTOR_RE = re.compile(r"^\s*\d{0,2}[a-z]?\s*(人間|人|AI|プログラム|外部サービス)\s*[｜|:：]")
MIXED_RE = re.compile(r"(人間|人|AI|プログラム)\s*[＋+]\s*(人間|人|AI|プログラム)")


class FlowMdError(RuntimeError):
    pass


def _shape_label(token: str) -> tuple[str, str]:
    for pat, kind in SHAPES:
        m = re.fullmatch(pat, token, flags=re.S)
        if m:
            return m.group(1), kind
    return token, "box"


def _clean(label: str) -> list[str]:
    parts = re.split(r"<br\s*/?>|\\n", label)
    return [re.sub(r"<[^>]+>", "", p).replace("&quot;", '"').strip() for p in parts if p.strip()]


def extract_mermaid(md: str) -> tuple[list[str], int]:
    """最初の ```mermaid ブロックの行と、その1行目の行番号（flow.md の行）。"""
    lines = md.splitlines()
    for i, line in enumerate(lines):
        if line.strip().startswith("```mermaid"):
            body: list[str] = []
            for j in range(i + 1, len(lines)):
                if lines[j].strip().startswith("```"):
                    return body, i + 2
                body.append(lines[j])
    raise FlowMdError("flow.md に Mermaid の図がありません（文章だけの図は機械では移しません）")


def parse_mermaid(body: list[str], first_line: int) -> dict[str, Any]:
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    lanes: list[dict[str, str]] = []
    lane_stack: list[str] = []

    def touch(nid: str, token: str, line_no: int) -> None:
        lane = lane_stack[-1] if lane_stack else MAIN_LANE
        if nid not in nodes:
            nodes[nid] = {"id": nid, "label": "", "shape": "box", "line": line_no, "lane": lane, "order": len(nodes)}
        if token:
            label, shape = _shape_label(token)
            if not nodes[nid]["label"]:
                nodes[nid].update(label=label, shape=shape, line=line_no, lane=lane)

    for off, raw in enumerate(body):
        line_no = first_line + off
        line = raw.split("%%")[0].rstrip().rstrip(";")
        if not line.strip() or SKIP_LINE_RE.match(line):
            continue
        sg = SUBGRAPH_RE.match(line)
        if sg:
            sid = sg.group(1) or f"lane{len(lanes) + 1}"
            title = (sg.group(2) or sg.group(3) or sid).strip().strip('"')
            lanes.append({"id": sid, "title": title})
            lane_stack.append(sid)
            continue
        if line.strip() == "end":
            if lane_stack:
                lane_stack.pop()
            continue
        pos = 0
        prev: str | None = None
        pending: tuple[str, str] | None = None
        while pos < len(line):
            m = NODE_RE.match(line, pos)
            if not m or m.end() == pos:
                break
            nid, token = m.group(1), m.group(2) or ""
            if nid == "end":
                break
            touch(nid, token, line_no)
            if prev and pending:
                arrow, cond = pending
                edges.append({"from": prev, "to": nid, "arrow": arrow, "condition": (cond or "").strip(), "line": line_no})
            prev, pending = nid, None
            pos = m.end()
            a = ARROW_RE.match(line, pos)
            if not a:
                break
            arrow, cond = a.group(1), a.group(2)
            inline = re.match(r"--\s+(.+?)\s+-->", arrow)
            if inline:
                arrow, cond = "-->", inline.group(1)
            pending = (arrow, cond or "")
            pos = a.end()
    if not nodes:
        raise FlowMdError("Mermaid の図から工程を読み取れませんでした")
    return {"nodes": nodes, "edges": edges, "lanes": lanes}


def _actor_from_label(lines: list[str]) -> str:
    text = " ".join(lines)
    if MIXED_RE.search(text):
        return ""
    m = LABEL_ACTOR_RE.match(lines[0]) if lines else None
    if m:
        return ff.ACTOR_NORMAL.get(m.group(1), "")
    found = {a for e, a in EMOJI_ACTOR.items() if e in text}
    return found.pop() if len(found) == 1 else ""


def _edge_kind(e: dict[str, Any], shape_from: str) -> str:
    dotted = e["arrow"].startswith("-.")
    cond = e["condition"]
    if dotted and re.search(r"次回|基準", cond):
        return "next_run"
    if dotted and re.search(r"取り直し|戻|やり直し|再", cond):
        return "retry"
    if cond and (shape_from == "diamond" or dotted):
        return "branch"
    return "branch" if cond and shape_from == "diamond" else "normal"


def purpose_from_md(md: str) -> str:
    """「## いまの結論」の下の最初の1行（無ければ未記入）。"""
    lines = md.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("## ") and "いまの結論" in line:
            for nxt in lines[i + 1 :]:
                if nxt.startswith("#"):
                    break
                if nxt.strip():
                    return re.sub(r"\*\*|`", "", nxt.strip())[:300]
    return UNFILLED


def convert_flowmd(md: str, *, agent_id: str, agent_dir: Path, name: str, generated_at: str) -> dict[str, Any]:
    body, first = extract_mermaid(md)
    g = parse_mermaid(body, first)
    raw_nodes = g["nodes"]
    # 番号は図に書かれた順（作者の番号の並び）。接続でたどり直さない
    order = sorted(raw_nodes, key=lambda k: raw_nodes[k]["order"])
    num = {nid: i for i, nid in enumerate(order, start=1)}
    rel_md = ff._rel(agent_dir / "flow.md")
    nodes_out: list[dict[str, Any]] = []
    for nid in order:
        n = raw_nodes[nid]
        parts = _clean(n["label"] or nid)
        actor = _actor_from_label(parts)
        title = re.sub(
            r"^\s*\d{0,2}[a-z]?\s*(?:人間|人|AI|プログラム|外部サービス)(?:\s*[＋+]\s*(?:人間|人|AI|プログラム|外部サービス))*\s*[｜|:：]\s*",
            "", parts[0],
        )
        title = re.sub(r"^\s*\d{1,2}[a-z]?\s+", "", title) or parts[0]
        ev = f"{rel_md} l.{n['line']} の Mermaid（{nid}）から機械変換（{generated_at}）。実物（スクリプト・ログ）は未照合"
        node = {
            "id": f"n{num[nid]:02d}",
            "source_id": f"{agent_id}-MD-{nid}",
            "number": num[nid],
            "lane": n["lane"],
            "title": title,
            "actor": actor or "未確認",
            "runtime_ai": (actor == "AI") if actor in ("AI", "プログラム") else None,
            "source_kind": f"mermaid/{n['shape']}",
            "executor": UNFILLED,
            "trigger": UNFILLED,
            "input": UNFILLED,
            "process": "\n".join(parts[1:]) or UNFILLED,
            "output": UNFILLED,
            "screen": UNFILLED,
            "report": UNFILLED,
            "success": UNFILLED,
            "partial": UNFILLED,
            "failure": UNFILLED,
            "decision": UNFILLED,
            "implementation": "未確認",
            "confirmed": "文書で照合（実ログ未確認）" if actor else "未確認",
            "run_state": "未検証",
            "evidence": ev + (f"。主体の根拠: {rel_md} l.{n['line']}（図の主体の記載）" if actor else ""),
        }
        nodes_out.append(node)
    lanes = [l for l in g["lanes"] if any(raw_nodes[x]["lane"] == l["id"] for x in order)]
    if any(raw_nodes[x]["lane"] == MAIN_LANE for x in order):
        lanes.insert(0, {"id": MAIN_LANE, "title": "本線（サブグラフの外）" if lanes else "本線"})
    edges_out = []
    for e in g["edges"]:
        edges_out.append({
            "from": f"n{num[e['from']]:02d}",
            "to": f"n{num[e['to']]:02d}",
            "condition": re.sub(r"<br\s*/?>", " ", e["condition"]).strip(),
            "kind": _edge_kind(e, raw_nodes[e["from"]]["shape"]),
            "status": "未確認",
        })
    data = {
        "schema_version": 1,
        "agent_id": agent_id,
        "flow_id": f"{agent_id}-from-flowmd",
        "title": f"{name}（flow.md の図から移した下書き）",
        "version": f"{generated_at[:10]} flow.md の Mermaid からの機械変換（下書き）",
        "reference_date": generated_at[:10],
        "purpose": purpose_from_md(md),
        "state": "draft",
        "confirmed_by": "",
        "confirmed_at": "",
        "source": {
            "kind": "flow.md",
            "path": rel_md,
            "mermaid_line": first,
            "generated_at": generated_at,
            "converter": "scripts/agent_flow_from_flowmd.py",
            "note": "flow.md の図は説明用の写し。今後直すのはこの flow.json（会話→PR）",
        },
        "runtime_ai_nodes": None,
        "legend": {
            "actor": ["人", "AI", "プログラム", "外部サービス", "未確認"],
            "implementation": ["未着手", "器だけ", "試運転", "稼働", "手動", "未確認"],  # 正の表 apps/jarvis-dashboard/config/agent_stages.json（2026-12-06）
            "edge_kind": ["normal", "branch", "retry", "next_run"],
        },
        "lanes": lanes or [{"id": MAIN_LANE, "title": "本線"}],
        "nodes": nodes_out,
        "edges": edges_out,
        "decided": [],
        "unconfirmed": [
            {"id": "FF1", "item": "主体は図の記載に根拠がある工程だけ入れた"},
            {"id": "FF2", "item": "入力・出力・成功／一部／失敗・判断・実装状態は図に欄が無く未記入。実物を見て埋め、根拠を evidence に書く"},
            {"id": "FF3", "item": "点線の接続は条件の言葉で retry／next_run／branch に機械で分けた。人と確かめる"},
        ],
    }
    counts = ff.fill_actors_from_docs(data, agent_dir)
    filled_from_label = sum(1 for n in nodes_out if "図の主体の記載" in n["evidence"])
    data["unconfirmed"][0]["item"] = (
        f"主体は図の記載に根拠がある工程 {filled_from_label} 件、CLAUDE.md・scripts の根拠で "
        f"{sum(v for k, v in counts.items() if k != '未確認')} 件を入れた（残り未確認 {counts['未確認']}）。根拠は各工程の evidence"
    )
    return data


def _registry() -> dict[str, Any]:
    return (yaml.safe_load(REG.read_text(encoding="utf-8")) or {}).get("agents") or {}


def build_for(aid: str, reg: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    row = reg.get(aid) or {}
    if not row.get("path"):
        raise FlowMdError(f"registry に {aid} がありません")
    folder = HUB / str(row["path"])
    md = folder / "flow.md"
    if not md.is_file():
        raise FlowMdError("flow.md がありません")
    now = datetime.now(JST).isoformat(timespec="seconds")
    data = convert_flowmd(md.read_text(encoding="utf-8"), agent_id=aid, agent_dir=folder, name=str(row.get("name") or aid), generated_at=now)
    return folder / "flow.json", data


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent")
    ap.add_argument("--all", action="store_true", help="FlowForge の閲覧リンクが無い社員を全部（既にある・停止は作らない）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--stdout", action="store_true")
    args = ap.parse_args()
    reg = _registry()
    if args.all:
        from jarvis_flowforge_share_fetch import SHARE_URLS

        with_ff = set((json.loads(SHARE_URLS.read_text(encoding="utf-8")).get("by_agent_id") or {}).keys())
        for aid in sorted(reg, key=str):
            aid = str(aid)
            if aid in with_ff:
                continue
            row = reg[aid] or {}
            out = HUB / str(row.get("path") or "") / "flow.json"
            status = str(row.get("status") or "")
            if out.exists():
                print(f"{aid}\t作らない\tflow.json が既にある（上書きしない）")
                continue
            if status.startswith(ff.SKIP_STATUS):
                print(f"{aid}\t作らない\t状態が「{status}」")
                continue
            try:
                out, data = build_for(aid, reg)
                if not args.dry_run:
                    ff.write_guarded(out, data)
                known = sum(1 for n in data["nodes"] if n["actor"] != "未確認")
                print(f"{aid}\t{'作った' if not args.dry_run else '作れる（dry-run）'}\t{len(data['nodes'])} 工程・主体を根拠つきで {known} 件")
            except (FlowMdError, ff.ConvertError) as e:
                print(f"{aid}\t作れない\t{e}")
        return 0
    if not args.agent:
        ap.error("--agent か --all を指定してください")
    try:
        out, data = build_for(str(args.agent), reg)
        if args.stdout:
            sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            return 0
        ff.write_guarded(out, data)
        print(f"書きました: {out}（{len(data['nodes'])} 工程・{len(data['edges'])} 接続）")
        return 0
    except (FlowMdError, ff.ConvertError) as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
