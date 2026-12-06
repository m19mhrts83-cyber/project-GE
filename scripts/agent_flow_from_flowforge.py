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
  主体は「未確認」、空欄は「未記入」のまま入れ、AI で埋めたふりをしない（設計書 §4）。
  例外: 説明欄に「■実行者: …」がある工程だけ、規則で主体を決める（fill_actors_from_executor_marks・2026-12-06）。
  既にある flow.json へ当てる時: python scripts/agent_flow_from_flowforge.py --fill-executor-marks [flow.json …]
  FlowForge の種類 claude は「AI」とは限らない（311 は Python の判定）。元の種類は source_kind に残す。
  接続の種類（retry／next_run）も無いので全部 normal。戻りは人と確かめて付ける。
ガード: 行き先に flow.json があれば何も書かずに止める（上書きの選択肢は作らない）。
"""

from __future__ import annotations

import argparse
import json
import re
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
    data = {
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
            "implementation": ["未着手", "器だけ", "試運転", "稼働", "手動", "未確認"],  # 正の表 apps/jarvis-dashboard/config/agent_stages.json（2026-12-06）
            "edge_kind": ["normal", "branch", "retry", "next_run"],
        },
        "lanes": lanes,
        "nodes": nodes_out,
        "edges": edges_out,
        "decided": [],
        "unconfirmed": unconfirmed,
    }
    fill_actors_from_executor_marks(data)
    return data


# ---------------------------------------------------------------- 説明欄の「■実行者」から主体（2026-12-06 松野さん）
# FlowForge の説明に「■実行者: プログラム＋補助AI」の形で書いてある時だけ、プログラムの規則で主体を決める。AI は呼ばない。
#   1つだけ  : プログラム→プログラム／AI→AI／人（〜）→人／Slack・外部サービス→外部サービス
#   組合せ   : AI を含む→AI（runtime_ai=true）／AI を含まず人を含む→人／それ以外でプログラムを含む→プログラム
#   決まっていない（「AIまたは人」など）・知らない言葉が混ざる → 未確認のまま
#   元の文字列は executor（「未記入」の時だけ）に残す。印が無い工程（開始・終了など）は触らない。
EXEC_MARK_RE = re.compile(r"■\s*実行者\s*[:：]\s*([^\n■]+)")
EXEC_EITHER_RE = re.compile(r"または|もしくは|あるいは|いずれか|どちらか|[/／]|\bor\b", re.I)
EXEC_SPLIT_RE = re.compile(r"\s*[＋+、,，・&＆]\s*")
EXEC_EXTERNAL = ("外部サービス", "Slack", "Gmail", "LINE", "Chatwork", "Google", "Notion", "Todoist", "GitHub", "Vercel")
EXEC_MARK_DATE = "2026-12-06"


def _exec_part(part: str) -> str | None:
    p = part.strip().strip("（）()「」 ")
    if not p:
        return None
    if re.search(r"AI|ＡＩ", p):
        return "AI"
    if re.match(r"(人間|人|松野|本人)", p):
        return "人"
    if "プログラム" in p or "スクリプト" in p:
        return "プログラム"
    if any(k.lower() in p.lower() for k in EXEC_EXTERNAL):
        return "外部サービス"
    return None


def actor_from_executor_mark(text: str) -> tuple[str, str] | None:
    """説明欄の「■実行者: …」から (主体, 元の文字列) を返す。印が無ければ None。決まらなければ主体は「未確認」。"""
    m = EXEC_MARK_RE.search(text or "")
    if not m:
        return None
    raw = m.group(1).strip()
    if not raw or EXEC_EITHER_RE.search(raw):
        return ("未確認", raw)
    kinds = [_exec_part(x) for x in EXEC_SPLIT_RE.split(raw) if x.strip()]
    if not kinds or None in kinds:
        return ("未確認", raw)
    if "AI" in kinds:
        return ("AI", raw)
    if "人" in kinds:
        return ("人", raw)
    if "プログラム" in kinds:
        return ("プログラム", raw)
    return ("外部サービス", raw)


def fill_actors_from_executor_marks(data: dict[str, Any]) -> list[dict[str, str]]:
    """主体が「未確認」の工程だけ、説明欄の「■実行者」から埋める。変えた工程の一覧を返す（印が無い工程は入れない）。"""
    rows: list[dict[str, str]] = []
    for node in data.get("nodes") or []:
        hit = actor_from_executor_mark(str(node.get("process") or ""))
        if not hit:
            continue
        actor, raw = hit
        before = str(node.get("actor") or "未確認")
        if before not in ("", "未確認"):
            continue
        if str(node.get("executor") or UNFILLED) in ("", UNFILLED):
            node["executor"] = raw
        rows.append({"id": str(node.get("id")), "number": str(node.get("number")), "before": before, "after": actor, "raw": raw})
        if actor == "未確認":
            continue
        node["actor"] = actor
        node["runtime_ai"] = (actor == "AI") if actor in ("AI", "プログラム") else None
        note = f"主体の根拠: 説明欄の「■実行者: {raw}」を規則で読んだ（{EXEC_MARK_DATE}〜・AI 不使用。実物は未照合）"
        if note not in str(node.get("evidence") or ""):
            node["evidence"] = f"{node.get('evidence', '')}。{note}".lstrip("。")
    filled = [r for r in rows if r["after"] != "未確認"]
    if filled:
        left = sum(1 for n in data.get("nodes") or [] if n.get("actor") in (None, "", "未確認"))
        for u in data.get("unconfirmed") or []:
            if u.get("id") == "FF1" and "■実行者" not in str(u.get("item") or ""):
                u["item"] = (
                    f"主体は説明欄の「■実行者」がある工程だけ規則で埋めた（{len(filled)} 工程）。"
                    f"残り {left} 工程は未確認（印が無い・「AIまたは人」のように決まっていない）。"
                    "FlowForge の種類は source_kind に残しただけ。実物（スクリプト・ログ）とはまだ照合していない"
                )
    return rows


def apply_executor_marks_to_file(path: Path, *, by: str = "", dry_run: bool = False) -> list[dict[str, str]]:
    """既にある flow.json に「■実行者」の規則を当てる（未確認の工程だけ）。変わった時だけ書き、review_log に1行足す。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = fill_actors_from_executor_marks(data)
    changed = [r for r in rows if r["after"] != r["before"]]
    if changed and not dry_run:
        log = data.setdefault("review_log", [])
        change = f"■実行者から主体を自動で埋めた（{EXEC_MARK_DATE}）"
        if not any(r.get("change") == change for r in log if isinstance(r, dict)):
            log.append({"date": EXEC_MARK_DATE, "change": change, "by": by or "scripts/agent_flow_from_flowforge.py", "source_url": ""})
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return rows


# ---------------------------------------------------------------- 根拠つきの主体（第2弾 2026-12-06）
# 主体は「CLAUDE.md・flow.md・scripts に根拠がある所だけ」埋める。根拠はファイル:行。無ければ未確認のまま。
# 決め方（プログラムの規則で決める。AI で推し量らない）:
#   人        … FlowForge の種類が human かつ、工程の題とよく似た文書の行に人の印（人が確かめる・（人）・松野・本人）がある
#   プログラム … 工程の文や、よく似た文書の行に出てくるスクリプト／workflow が実在し、その中に AI の呼び出しが無い
#   AI        … 同じく実在するスクリプトに AI の呼び出し（anthropic／openai／genai の import・claude -p など）がある
DOC_NAMES = ("flow.md", "CLAUDE.md")
HUMAN_MARK_RE = re.compile(r"人が確かめる|（人）|\(人\)|\|\s*人\s*\||松野|本人|人が")
SCRIPT_REF_RE = re.compile(r"[A-Za-z0-9_\-./]+\.(?:py|sh|mjs|cjs|ts|yml|yaml)\b|\bjarvis_[a-z0-9_]{3,}\b")
AI_CALL_RE = re.compile(
    r"^\s*(?:import|from)\s+(?:anthropic|openai|google\.genai|google\.generativeai)\b"
    r"|\bclaude\s+-p\b|api\.anthropic\.com|api\.openai\.com|generativelanguage\.googleapis\.com",
    re.M,
)
MATCH_MIN = 0.34
# 工程の文書に「7 プログラム:」「8 人間｜」の形で主体が書いてある時（作業フロー確認の書き方）
NUM_ACTOR_RE = re.compile(r"(?<![\d.])(\d{1,2})\s*(人間|人|AI|プログラム|外部サービス)(＋[^:：｜|]{1,8})?\s*[:：｜|]")
TITLE_NUM_RE = re.compile(r"^\s*(\d{1,2})\s")
ACTOR_NORMAL = {"人間": "人", "人": "人", "AI": "AI", "プログラム": "プログラム", "外部サービス": "外部サービス"}


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"[\s`*|｜（）()「」『』【】:：、。・/／\-]+", "", text)
    return {t[i : i + 2] for i in range(len(t) - 1)}


def _similar(a: str, b: str) -> float:
    x, y = _bigrams(a), _bigrams(b)
    if not x or not y:
        return 0.0
    return len(x & y) / min(len(x), len(y))


def _doc_lines(agent_dir: Path) -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []
    for name in DOC_NAMES:
        f = agent_dir / name
        if not f.is_file():
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), start=1):
            if len(line.strip()) >= 6:
                out.append((name, i, line))
    return out


def _resolve_script(ref: str, agent_dir: Path) -> Path | None:
    name = Path(ref).name
    if "*" in name or len(name) < 4:
        return None
    names = [name] if "." in name else [name + ".py", name + ".sh"]
    for base in (agent_dir / "scripts", REPO / "scripts", REPO / ".github" / "workflows", agent_dir):
        for nm in names:
            cand = base / nm
            if cand.is_file():
                return cand
    direct = REPO / ref
    return direct if direct.is_file() else None


def _ai_call_line(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    m = AI_CALL_RE.search(text)
    return text[: m.start()].count("\n") + 1 if m else 0


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO))
    except ValueError:
        return path.name


def fill_actors_from_docs(data: dict[str, Any], agent_dir: Path, ff_kinds: dict[str, str] | None = None) -> dict[str, int]:
    """data（convert の結果）の主体を、根拠がある工程だけ埋める。数を返す。上書きは「未確認」の工程だけ。"""
    lines = _doc_lines(agent_dir)
    counts = {"人": 0, "プログラム": 0, "AI": 0, "外部サービス": 0, "未確認": 0}
    labeled: dict[str, tuple[str, str, int, str]] = {}
    for name, no, line in lines:
        for m in NUM_ACTOR_RE.finditer(line):
            if m.group(3):  # 「AI＋既存処理」のような混ざりは決めない
                continue
            labeled.setdefault(m.group(1), (ACTOR_NORMAL[m.group(2)], name, no, line[max(0, m.start() - 4) : m.start() + 56]))
    for node in data.get("nodes") or []:
        if node.get("actor") not in (None, "", "未確認"):
            continue
        title = str(node.get("title") or "")
        scored = sorted(
            ((sc, name, no, line) for name, no, line in lines if (sc := _similar(title, line)) >= MATCH_MIN),
            key=lambda x: -x[0],
        )
        best = scored[0] if scored else None
        human_hit = next((x for x in scored[:5] if HUMAN_MARK_RE.search(x[3])), None)
        tnum = TITLE_NUM_RE.match(title)
        label = labeled.get(tnum.group(1)) if tnum else None
        texts = [title, str(node.get("executor") or ""), str(node.get("process") or "")]
        if best:
            texts.append(best[3])
        scripts: list[Path] = []
        for t in texts:
            for ref in SCRIPT_REF_RE.findall(t):
                sp = _resolve_script(ref, agent_dir)
                if sp and sp not in scripts:
                    scripts.append(sp)
        kind = (node.get("source_kind") or "").split("/")[0]
        where = ""
        if best:
            excerpt = re.sub(r"\s+", " ", best[3].strip())[:60]
            where = f"{_rel(agent_dir / best[1])} l.{best[2]}「{excerpt}」"
        actor = "未確認"
        why = ""
        if label:
            ex = re.sub(r"\s+", " ", label[3].strip())[:60]
            actor, why = label[0], f"{_rel(agent_dir / label[1])} l.{label[2]}「{ex}」（工程番号と主体の記載）"
        elif kind == "human" and human_hit:
            ex = re.sub(r"\s+", " ", human_hit[3].strip())[:60]
            actor, why = "人", f"{_rel(agent_dir / human_hit[1])} l.{human_hit[2]}「{ex}」（人の印）"
        elif scripts:
            ai_hits = [(sp, _ai_call_line(sp)) for sp in scripts]
            ai_hits = [(sp, ln) for sp, ln in ai_hits if ln]
            if ai_hits:
                sp, ln = ai_hits[0]
                actor, why = "AI", f"{_rel(sp)} l.{ln}（AI の呼び出し）" + (f"・{where}" if where else "")
            else:
                actor = "プログラム"
                why = "・".join(f"{_rel(sp)}（AI の呼び出しなし・grep）" for sp in scripts[:3]) + (f"・{where}" if where else "")
        counts[actor] += 1
        if actor == "未確認":
            if where:
                node["evidence"] = f"{node.get('evidence', '')}。照合の候補: {where}（主体を決める印なし）"
            continue
        node["actor"] = actor
        node["runtime_ai"] = (actor == "AI") if actor in ("AI", "プログラム") else None
        node["evidence"] = f"{node.get('evidence', '')}。主体の根拠: {why}"
        node["confirmed"] = "文書で照合（実ログ未確認）"
    for u in data.get("unconfirmed") or []:
        if u.get("id") == "FF1":
            u["item"] = (
                f"主体は文書（{'・'.join(DOC_NAMES)}）と scripts に根拠がある工程だけ埋めた"
                f"（人 {counts['人']}・プログラム {counts['プログラム']}・AI {counts['AI']}・外部サービス {counts['外部サービス']}・未確認 {counts['未確認']}）。"
                "根拠は各工程の evidence。照合は文字の似かたによる機械の当て込みなので、人が確かめるまで下書き"
            )
    return counts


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


SKIP_STATUS = ("停止", "廃止")


def batch_drafts(*, share_dir: Path | None, fill: bool, dry_run: bool) -> list[dict[str, str]]:
    """閲覧リンクのある社員を全部まわし、下書きを作る。既にある flow.json・停止／廃止の社員は作らない。"""
    import time

    from jarvis_flowforge_share_fetch import DEFAULT_BASE, SHARE_URLS, fetch_share, share_id_from_url

    urls = (json.loads(SHARE_URLS.read_text(encoding="utf-8")).get("by_agent_id") or {})
    reg = (yaml.safe_load(REG.read_text(encoding="utf-8")) or {}).get("agents") or {}
    rows: list[dict[str, str]] = []
    for aid in sorted(urls, key=str):
        row = reg.get(aid) or {}
        status = str(row.get("status") or "")
        if not row.get("path"):
            rows.append({"agent": aid, "result": "作らない", "why": "registry に無い"})
            continue
        out = HUB / str(row["path"]) / "flow.json"
        if out.exists():
            rows.append({"agent": aid, "result": "作らない", "why": "flow.json が既にある（上書きしない）"})
            continue
        if status.startswith(SKIP_STATUS):
            rows.append({"agent": aid, "result": "作らない", "why": f"状態が「{status}」"})
            continue
        try:
            share_id = share_id_from_url(urls[aid])
            cached = share_dir / f"{aid}.json" if share_dir else None
            if cached and cached.is_file():
                raw = json.loads(cached.read_text(encoding="utf-8"))
                payload = raw.get("payload", raw)
            else:
                try:
                    payload = fetch_share(DEFAULT_BASE, share_id, 30.0)
                except SystemExit as e:  # share_fetch は HTTP の失敗で SystemExit を投げる
                    raise ConvertError(str(e)) from e
                time.sleep(2.5)  # FlowForge は 1 分 30 回まで
            fetched = datetime.now(JST).isoformat(timespec="seconds")
            data = convert(payload, agent_id=aid, share_id=share_id, fetched_at=fetched)
            counts = fill_actors_from_docs(data, out.parent) if fill else {}
            if not dry_run:
                write_guarded(out, data)
            filled = sum(v for k, v in counts.items() if k != "未確認")
            rows.append({
                "agent": aid, "result": "作った" if not dry_run else "作れる（dry-run）",
                "why": f"{len(data['nodes'])} 工程・主体を根拠つきで {filled} 件（残り未確認 {counts.get('未確認', len(data['nodes']))}）",
            })
        except ConvertError as e:
            rows.append({"agent": aid, "result": "作れない", "why": str(e)[:160]})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", help="社員 id（例 311）")
    ap.add_argument("--all", action="store_true", help="閲覧リンクのある社員を全部（既にある・停止は作らない）")
    ap.add_argument("--share-dir", type=Path, help="--all で使う取得済み JSON の置き場（<id>.json）")
    ap.add_argument("--fill-from-docs", action="store_true", help="主体を CLAUDE.md・flow.md・scripts の根拠がある所だけ埋める")
    ap.add_argument("--dry-run", action="store_true", help="--all で書かずに一覧だけ")
    ap.add_argument("--share-json", type=Path, help="share_fetch で保存した JSON（無ければ閲覧リンクから取る）")
    ap.add_argument("--share", help="shareId を直接指定")
    ap.add_argument("--out", type=Path, help="書き出し先（既定は registry の社員フォルダ/flow.json）")
    ap.add_argument("--stdout", action="store_true", help="書かずに標準出力へ")
    ap.add_argument(
        "--fill-executor-marks", nargs="*", type=Path, metavar="FLOW_JSON",
        help="既にある flow.json の未確認の主体を、説明欄の「■実行者」から埋める（指定なしなら社員フォルダの flow.json 全部）",
    )
    args = ap.parse_args()
    if args.fill_executor_marks is not None:
        paths = args.fill_executor_marks or sorted(HUB.rglob("flow.json"))
        for path in paths:
            rows = apply_executor_marks_to_file(path, dry_run=args.dry_run)
            for r in rows:
                print(f"{_rel(path)}\t{r['number']}\t{r['id']}\t{r['before']}→{r['after']}\t{r['raw']}")
        return 0
    if args.all:
        rows = batch_drafts(share_dir=args.share_dir, fill=args.fill_from_docs, dry_run=args.dry_run)
        for r in rows:
            print(f"{r['agent']}\t{r['result']}\t{r['why']}")
        made = sum(1 for r in rows if r["result"].startswith("作"))
        print(f"— 作った {sum(1 for r in rows if r['result'] == '作った')}・作れない {sum(1 for r in rows if r['result'] == '作れない')}・作らない {sum(1 for r in rows if r['result'] == '作らない')}（全 {len(rows)}）")
        return 0
    if not args.agent:
        ap.error("--agent か --all を指定してください")
    try:
        aid = str(args.agent)
        share_id = args.share or ""
        if args.share_json:
            raw = json.loads(args.share_json.read_text(encoding="utf-8"))
            payload = raw.get("payload", raw) if isinstance(raw, dict) and "flow" not in raw else raw
        else:
            from jarvis_flowforge_share_fetch import DEFAULT_BASE, fetch_share

            share_id = share_id or _share_id_for_agent(aid)
            payload = fetch_share(DEFAULT_BASE, share_id, 30.0)
        fetched = datetime.now(JST).isoformat(timespec="seconds")
        data = convert(payload, agent_id=aid, share_id=share_id, fetched_at=fetched)
        out = args.out or agent_flow_path(aid)
        if args.fill_from_docs:
            fill_actors_from_docs(data, out.parent)
        if args.stdout:
            sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            return 0
        write_guarded(out, data)
        print(f"書きました: {out}（{len(data['nodes'])} 工程・{len(data['edges'])} 接続）")
        return 0
    except ConvertError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
