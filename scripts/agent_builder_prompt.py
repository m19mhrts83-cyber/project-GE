#!/usr/bin/env python3
"""社員ビルダー: 社員フォルダの flow.json から「社員を作る」プロンプトと工程図（Mermaid）を作る。

AI は呼ばない（テンプレート差し込みだけ）。ダッシュボード（/agent-team/[id]）の表示と
CLI の出力は、この1つの生成器から出す（同じ flow.json から同じ文になる）。

使い方:
  python scripts/agent_builder_prompt.py --agent 613              # 自分用（profile の値を差し込む）
  python scripts/agent_builder_prompt.py --agent 613 --mode share # 配布用（変数のまま）
  python scripts/agent_builder_prompt.py --agent 613 --profile config/profile.yaml
  python scripts/agent_builder_prompt.py --export                 # ダッシュ用の写しを作る
  python scripts/agent_builder_prompt.py --export --check         # 写しが最新かだけ確かめる

profile: 既定は config/profile.example.yaml（Git にある見本。秘密・個人の値は入れない）。
  個人の値で出したい時だけ --profile config/profile.yaml（Git に入れない）を渡す。
  ダッシュの写しは CI と同じ結果にするため、常に見本で作る。

プロンプトの構成（並びと進め方）は、池田朋弘さん（Workstyle Evolution）のハンズオン
「自分専用AIエージェントチーム構築術」の配布プロンプトの型を参考にした。本文は自作で、原文は写していない。
設計: 社員ビルダー設計書 2026-12-06（§3・§5）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_profile  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
HUB_REL = "docs/AIエージェントチーム"
HUB = REPO / HUB_REL
REG = HUB / "agents_registry.yaml"
PROFILE_EXAMPLE = REPO / "config" / "profile.example.yaml"
SCHEMA = REPO / "config" / "agent_flow.schema.json"
DASH_FLOWS = REPO / "apps" / "jarvis-dashboard" / "data" / "agentFlows"
BUILDER_DIR = HUB / "社員ビルダー"
HEARING_PROMPT = BUILDER_DIR / "導入の聞き取りプロンプト.md"
# 判断ログ（採用済みの基準）の写し。scripts/agent_decisions_sync.py が作る（本文は入れない・第2弾 2026-12-06）
DECISIONS_COPY = REPO / "apps" / "jarvis-dashboard" / "data" / "agentDecisions.json"

SCHEMA_VERSION = 1
SOURCE_NOTE = (
    "構成（並びと進め方）は池田朋弘さん（Workstyle Evolution）のハンズオン"
    "「自分専用AIエージェントチーム構築術」の配布プロンプトの型を参考。本文は自作。"
)

ACTORS = ("人", "AI", "プログラム", "外部サービス")
IMPL_KINDS = ("実装済", "一部", "手動", "未実装", "未確認")
STEP_ACTION = {
    "実装済": "動きを確かめるだけ。直さない",
    "一部": "足りない所だけ作る",
    "手動": "人向けの手順書を書く。自動にしない",
    "未実装": "作る。確かめ方も用意する",
    "未確認": "まず実物（スクリプト・ログ）を見て今の状態を確かめ、flow.json に根拠つきで書く。作るのはその後",
}
UNFILLED = "未記入"
MAX_RETRY_DEFAULT = 2
LONG_PROMPT_CHARS = 15000  # これを超えたら冒頭に「まず⓪〜②だけ」の注意を入れる


class FlowError(ValueError):
    """flow.json が読めない・形が合わない。基準なし・工程なしとは扱わず止める。"""


# ---------------------------------------------------------------- profile


def load_profile(path: Path | None = None) -> dict[str, Any]:
    """既定は見本。repo.web_base が空なら git remote／GITHUB_REPOSITORY から作る（agent_profile）。"""
    try:
        return agent_profile.load(path or PROFILE_EXAMPLE)
    except agent_profile.ProfileError as e:
        raise FlowError(str(e)) from e


def flatten_profile(data: dict[str, Any], prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in data.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(flatten_profile(v, key + "."))
        elif isinstance(v, list):
            out[key] = "・".join(str(x) for x in v)
        elif v is not None:
            out[key] = str(v)
    return out


VAR_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")


def fill_vars(text: str, values: dict[str, str] | None) -> str:
    """{{key}} を profile の値へ。values=None（配布用）なら変数のまま。値が空・無いキーも残す。"""
    if values is None:
        return text

    def rep(m: re.Match[str]) -> str:
        v = values.get(m.group(1), "")
        return v if v else m.group(0)

    return VAR_RE.sub(rep, text)


# ---------------------------------------------------------------- schema

_JSON_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def schema_errors(value: Any, schema: dict[str, Any], where: str = "$") -> list[str]:
    """config/agent_flow.schema.json を確かめる小さな検査（type・required・properties・items・enum・minLength・minItems）。

    CI に jsonschema を足さないため、使う語だけを実装した。
    """
    errs: list[str] = []
    t = schema.get("type")
    if t:
        types = t if isinstance(t, list) else [t]
        if not any(_JSON_TYPES[x](value) for x in types):
            return [f"{where}: 型が {'/'.join(types)} ではありません"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{where}: {value!r} は {schema['enum']} のどれでもありません")
    if isinstance(value, str) and len(value) < int(schema.get("minLength", 0)):
        errs.append(f"{where}: 空です")
    if isinstance(value, list):
        if len(value) < int(schema.get("minItems", 0)):
            errs.append(f"{where}: {schema['minItems']} 件以上要ります")
        if isinstance(schema.get("items"), dict):
            for i, v in enumerate(value):
                errs += schema_errors(v, schema["items"], f"{where}[{i}]")
    if isinstance(value, dict):
        for k in schema.get("required") or []:
            if k not in value:
                errs.append(f"{where}: {k} がありません")
        for k, sub in (schema.get("properties") or {}).items():
            if k in value:
                errs += schema_errors(value[k], sub, f"{where}.{k}")
    return errs


def validate_flow_schema(raw: Any) -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    errs = schema_errors(raw, schema)
    if errs:
        raise FlowError("flow.json が契約（config/agent_flow.schema.json）に合いません: " + " ／ ".join(errs[:8]))


# ---------------------------------------------------------------- registry


def load_registry() -> dict[str, Any]:
    return yaml.safe_load(REG.read_text(encoding="utf-8")) or {}


def base_status(raw: Any) -> str:
    t = str(raw or "").strip() or "候補"
    for st in ("運用確認", "設計中", "運用", "停止", "候補"):
        if t == st or t.startswith(st + "（") or t.startswith(st + "("):
            return st
    if t.startswith("廃止"):
        return "停止"
    return t


def build_mode(agent_id: str, registry: dict[str, Any], hub: Path = HUB) -> str:
    """既存社員を作り直さないガード（画面とプロンプトの出し分け）。

    - new: registry に id が無く、フォルダも無い → 「社員を作る」
    - diff: registry に id がある、またはフォルダがある → 差分だけ（既存ファイルは上書きしない）
    - stopped: 停止の社員 → ボタンを出さない
    """
    agents = registry.get("agents") or {}
    row = agents.get(agent_id) or agents.get(str(agent_id))
    if row and base_status(row.get("status")) == "停止":
        return "stopped"
    if row:
        return "diff"
    for folder in hub.glob(f"*/{agent_id}_*"):
        if folder.is_dir():
            return "diff"
    return "new"


# ---------------------------------------------------------------- flow.json


def impl_kind(raw: Any) -> str:
    t = str(raw or "").strip()
    if t.startswith("実装済"):
        return "実装済"
    if t.startswith("一部"):
        return "一部"
    if t.startswith("手動"):
        return "手動"
    if t.startswith("未実装"):
        return "未実装"
    return "未確認"


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return "・".join(_text(x) for x in v if _text(x))
    if isinstance(v, dict):
        return "・".join(f"{k}: {_text(x)}" for k, x in v.items() if _text(x))
    return str(v).strip()


def _item_text(row: Any, keys: tuple[str, ...]) -> str:
    if isinstance(row, str):
        return row
    if not isinstance(row, dict):
        return _text(row)
    head = str(row.get("id") or "").strip()
    body = ""
    for k in keys:
        if row.get(k):
            body = _text(row[k])
            break
    return f"{head} {body}".strip()


NODE_FIELDS = (
    "trigger", "input", "process", "output", "screen", "report",
    "success", "partial", "failure", "decision", "evidence",
)


def normalize_flow(raw: Any, *, agent_id: str, flow_rel: str) -> dict[str, Any]:
    """flow.json（613・614 の形、FlowForge から移した下書き）を画面とプロンプト用にそろえる。"""
    if not isinstance(raw, dict):
        raise FlowError("flow.json の先頭が object ではありません")
    validate_flow_schema(raw)
    nodes_raw = raw.get("nodes")
    edges_raw = raw.get("edges") or []
    if not isinstance(nodes_raw, list) or not nodes_raw:
        raise FlowError("nodes がありません")
    lanes_raw = raw.get("lanes") or []
    lane_titles = {str(l.get("id")): str(l.get("title") or l.get("id")) for l in lanes_raw if isinstance(l, dict)}
    lane_order = [str(l.get("id")) for l in lanes_raw if isinstance(l, dict)]

    nodes: list[dict[str, Any]] = []
    seen: set[str] = set()
    numbers: set[int] = set()
    for i, n in enumerate(nodes_raw, start=1):
        if not isinstance(n, dict) or not n.get("id"):
            raise FlowError(f"{i} 番目の node に id がありません")
        nid = str(n["id"])
        if nid in seen:
            raise FlowError(f"node id が重複しています: {nid}")
        seen.add(nid)
        try:
            number = int(n.get("number") or i)
        except (TypeError, ValueError) as e:
            raise FlowError(f"node {nid} の number が数ではありません") from e
        if number in numbers:
            raise FlowError(f"工程番号が重複しています: {number}")
        numbers.add(number)
        lane = str(n.get("lane") or "main")
        if lane not in lane_titles:
            lane_titles[lane] = lane
            lane_order.append(lane)
        actor = str(n.get("actor") or "未確認").strip()
        if actor not in ACTORS:
            actor = "未確認"
        runtime_ai = n.get("runtime_ai")
        if runtime_ai is None:
            runtime_ai = True if actor == "AI" else (None if actor == "未確認" else False)
        node = {
            "id": nid,
            "source_id": str(n.get("source_id") or nid),
            "number": number,
            "lane": lane,
            "title": str(n.get("title") or UNFILLED),
            "actor": actor,
            "executor": _text(n.get("executor")) or UNFILLED,
            "runtime_ai": runtime_ai,
            "implementation": impl_kind(n.get("implementation")),
            "implementation_raw": _text(n.get("implementation")) or "未確認",
            "confirmed": _text(n.get("confirmed")) or "未確認",
            "run_state": _text(n.get("run_state")) or "未実行",
            "artifacts": [
                {"path": str(a.get("path") or a), "kind": str(a.get("kind") or "")}
                if isinstance(a, dict) else {"path": str(a), "kind": ""}
                for a in (n.get("artifacts") or [])
            ],
            "uses": [str(u) for u in (n.get("uses") or [])],
            # 人向けの言い換え（平易な動詞。無ければ工程名から括弧・記号を落とした物。2026-12-06）
            "plain_title": _text(n.get("plain_title")),
        }
        for f in NODE_FIELDS:
            node[f] = _text(n.get(f)) or UNFILLED
        nodes.append(node)
    nodes.sort(key=lambda x: x["number"])

    edges: list[dict[str, Any]] = []
    for e in edges_raw:
        if not isinstance(e, dict):
            continue
        a, b = str(e.get("from") or ""), str(e.get("to") or "")
        if a not in seen or b not in seen:
            raise FlowError(f"接続先が無い工程を指しています: {a}→{b}")
        kind = str(e.get("kind") or "normal")
        if kind not in ("normal", "branch", "retry", "next_run"):
            kind = "normal"
        edge = {
            "from": a,
            "to": b,
            "condition": _text(e.get("condition")),
            "kind": kind,
            "status": _text(e.get("status")) or "未確認",
        }
        if _text(e.get("plain_condition")):
            edge["plain_condition"] = _text(e.get("plain_condition"))  # 人向けの層に出す条件（平易な言葉）
        if kind == "retry":
            edge["max_retry"] = int(e.get("max_retry") or MAX_RETRY_DEFAULT)
            edge["stop_condition"] = _text(e.get("stop_condition")) or f"{edge['max_retry']}回で止めて人へ"
        edges.append(edge)

    used_lanes = {n["lane"] for n in nodes}
    lane_plain = {str(l.get("id")): _text(l.get("plain_title")) for l in lanes_raw if isinstance(l, dict) and _text(l.get("plain_title"))}
    lanes = [
        {"id": lid, "title": lane_titles[lid], "count": sum(1 for n in nodes if n["lane"] == lid), **({"plain_title": lane_plain[lid]} if lid in lane_plain else {})}
        for lid in lane_order if lid in used_lanes
    ]
    decided = raw.get("decided")
    decided_rows = decided if isinstance(decided, list) else []
    unconfirmed_rows = raw.get("unconfirmed") or []
    state = str(raw.get("state") or "").strip()
    if state not in ("draft", "confirmed"):
        state = "draft"
    source = raw.get("source") if isinstance(raw.get("source"), dict) else None
    flow = {
        "schema_version": SCHEMA_VERSION,
        "agent_id": agent_id,
        "flow_id": str(raw.get("flow_id") or agent_id),
        "flow_json_path": flow_rel,
        "title": str(raw.get("title") or f"{agent_id} 作業フロー"),
        "purpose": _text(raw.get("purpose")) or UNFILLED,
        "version": _text(raw.get("version")) or UNFILLED,
        "reference_date": _text(raw.get("reference_date")) or UNFILLED,
        "state": state,
        "confirmed_by": _text(raw.get("confirmed_by")),
        "confirmed_at": _text(raw.get("confirmed_at")),
        "source": source,
        "lanes": lanes,
        "nodes": nodes,
        "edges": edges,
        "decided": [_item_text(r, ("decision", "item", "text")) for r in decided_rows],
        "unconfirmed": [_item_text(r, ("item", "text", "note")) for r in unconfirmed_rows],
        "acceptance": [_text(a) for a in (raw.get("acceptance") or []) if _text(a)],
        "review_log": [
            {
                "date": _text(r.get("date")),
                "change": _text(r.get("change")),
                "decided_by": _text(r.get("decided_by")),
                "why": _text(r.get("why")),
                "by": _text(r.get("by")),
                "source_url": _text(r.get("source_url")),
                "pr": _text(r.get("pr")),
            }
            for r in (raw.get("review_log") or []) if isinstance(r, dict)
        ],
    }
    flow["plain"] = _plain_block(raw.get("plain"))
    flow["counts"] = {
        "nodes": len(nodes),
        "edges": len(edges),
        "runtime_ai": sum(1 for n in nodes if n["runtime_ai"] is True),
        "runtime_ai_unknown": sum(1 for n in nodes if n["runtime_ai"] is None),
        "actor_unconfirmed": sum(1 for n in nodes if n["actor"] == "未確認"),
        "unfilled_nodes": sum(
            1 for n in nodes if any(n[f] == UNFILLED for f in ("input", "output", "success", "failure"))
        ),
        "by_impl": {k: sum(1 for n in nodes if n["implementation"] == k) for k in IMPL_KINDS},
        "by_kind": {k: sum(1 for e in edges if e["kind"] == k) for k in ("normal", "branch", "retry", "next_run")},
    }
    return flow


def _plain_block(raw: Any) -> dict[str, Any]:
    """人向けの層（社員ページの上半分）。flow.json の plain。無い欄は空（画面は他の情報から出すか「未記入」）。"""
    r = raw if isinstance(raw, dict) else {}

    def rows(k: str) -> list[str]:
        v = r.get(k)
        return [_text(x) for x in v if _text(x)] if isinstance(v, list) else ([_text(v)] if _text(v) else [])

    return {
        "one_line": _text(r.get("one_line")),
        "when": rows("when"),
        "looks_at": rows("looks_at"),
        "outputs": rows("outputs"),
        "owner_judges": rows("owner_judges"),
    }


def plain_title(node: dict[str, Any]) -> str:
    """人向けの工程名。plain_title が無ければ、工程名から括弧書き・先頭の「A:」などを落とす（言い換えはしない）。"""
    if node.get("plain_title"):
        return str(node["plain_title"])
    t = re.sub(r"[（(][^）)]*[）)]", "", str(node.get("title") or ""))
    t = re.sub(r"^\s*[A-Z]\s*[:：]\s*", "", t)
    return re.sub(r"\s+", " ", t).strip() or str(node.get("title") or "")


def load_flow(agent_id: str, registry: dict[str, Any], hub: Path = HUB) -> dict[str, Any] | None:
    """registry の path から flow.json を読む。無ければ None（今の表示のまま）。壊れていれば FlowError。"""
    row = (registry.get("agents") or {}).get(agent_id)
    if not row or not row.get("path"):
        return None
    p = hub / str(row["path"]) / "flow.json"
    if not p.is_file():
        return None
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise FlowError(f"{agent_id}: flow.json が JSON として読めません（{e}）") from e
    return normalize_flow(raw, agent_id=agent_id, flow_rel=f"{HUB_REL}/{row['path']}/flow.json")


# ---------------------------------------------------------------- Mermaid


def _mm(text: str, limit: int = 28) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    if len(t) > limit:
        t = t[: limit - 1] + "…"
    return t.replace('"', "'").replace("<", "‹").replace(">", "›").replace("#", "＃").replace("|", "／")


SUBGRAPH_MAX = 20
ACTOR_ICON = {"人": "👤", "AI": "🤖", "プログラム": "⚙️", "外部サービス": "🌐", "未確認": "❔"}
ACTOR_CLASS = {"人": "human", "AI": "ai", "プログラム": "prog", "外部サービス": "ext", "未確認": "unk"}


# 報告・合図の出口（2026-12-06 松野さん: 図で「どこへ合図・報告が出るか」を見えるように。いけとも式の「開始トリガー／終了報告」に寄せる）
REPORT_EMPTY = {"", "未記入", "なし", "—", "-"}
CHANNEL_RE = re.compile(r"#([a-z][a-z0-9_-]{1,30})")
CHANNEL_STYLE = {
    # チャンネル: (図の色, 矢印の言葉)
    "report": ("#15803d", "報告"),
    "consult": ("#c2410c", "相談"),
    "ops": ("#b91c1c", "異常"),
}


def node_report_channels(node: dict[str, Any], *, title_only: bool = False) -> list[str]:
    """工程が合図・報告を出す Slack のチャンネル。report 欄が空なら工程名から。チャンネルが無く Slack とだけある時は "slack"。

    title_only: 工程名に Slack・#チャンネルがある「知らせる工程」だけ（工程が多い図で線が絡まないように）。"""
    rep = _text(node.get("report"))
    title = _text(node.get("_orig_title") or node.get("title"))
    src = title if title_only else (rep if rep not in REPORT_EMPTY else title)
    chans: list[str] = []
    for m in CHANNEL_RE.finditer(src):
        if m.group(1) not in chans:
            chans.append(m.group(1))
    if not chans and re.search(r"slack", src, re.I) and not re.search(r"送信しない|整形", src):
        chans.append("slack")
    return chans


def start_label(agent: dict[str, Any] | None) -> str:
    """開始のきっかけ（registry の trigger／schedule）。無ければ空。"""
    if not agent:
        return ""
    trig, sched = _text(agent.get("trigger")), _text(agent.get("schedule"))
    parts = [x for x in (trig, sched) if x]
    return "・".join(parts)


def build_mermaid(
    flow: dict[str, Any],
    *,
    with_returns: bool,
    agent: dict[str, Any] | None = None,
    lanes: bool = True,
    title_limit: int = 28,
) -> str:
    """工程図。通常の流れ（normal・branch）だけ／戻り（retry＝点線・next_run＝太線）も出す。

    いけとも式に寄せて、開始のきっかけ（▶）と、合図・報告の出口（📣 Slack #チャンネル）を別の形・色で描く。
    """
    lines = ["flowchart TD"]
    by_lane: dict[str, list[dict[str, Any]]] = {}
    for n in flow["nodes"]:
        by_lane.setdefault(n["lane"], []).append(n)
    # 工程が多い時（613 は31）はレーンの枠を描かない。枠があると横に広がり余白だらけになるため、
    # 工程名の頭にレーン番号（L1…）を付けて代わりにする
    use_lanes = lanes and len(flow["nodes"]) <= SUBGRAPH_MAX
    for i, lane in enumerate(flow["lanes"]):
        if use_lanes:
            lines.append(f'  subgraph L{i}["{_mm(lane["title"], 40)}"]')
        for n in by_lane.get(lane["id"], []):
            icon = ACTOR_ICON.get(n["actor"], "❔")
            tag = "" if use_lanes or not lanes else f"L{i + 1}・"
            lines.append(f'    {_safe_id(n["id"])}["{tag}{n["number"]} {icon} {_mm(n["title"], title_limit)}"]')
        if use_lanes:
            lines.append("  end")
    link = 0  # linkStyle の番号（描いた矢印の順）
    link_styles: list[str] = []
    # 開始のきっかけ: 入ってくる矢印の無い工程へ
    start = start_label(agent)
    if start and flow["nodes"]:
        incoming = {e["to"] for e in flow["edges"] if e["kind"] in ("normal", "branch")}
        entries = [n for n in flow["nodes"] if n["id"] not in incoming][:3] or flow["nodes"][:1]
        lines.append(f'  start_(["▶ きっかけ: {_mm(start, 34)}"])')
        for n in entries:
            lines.append(f"  start_ --> {_safe_id(n['id'])}")
            link_styles.append(f"  linkStyle {link} stroke:#0f766e,stroke-width:2px")
            link += 1
    for e in flow["edges"]:
        if e["kind"] in ("retry", "next_run") and not with_returns:
            continue
        a, b = _safe_id(e["from"]), _safe_id(e["to"])
        label = _mm(e["condition"], 16) if e["condition"] else ""
        arrow = {"retry": "-.->", "next_run": "==>"}.get(e["kind"], "-->")
        lines.append(f'  {a} {arrow}|"{label}"| {b}' if label else f"  {a} {arrow} {b}")
        link += 1
    # 合図・報告の出口（Slack のチャンネルごとに1つ）。矢印は色つきの破線で、工程の流れと分ける
    reporters: dict[str, list[dict[str, Any]]] = {}
    title_only = len(flow["nodes"]) > SUBGRAPH_MAX
    for n in flow["nodes"]:
        for ch in node_report_channels(n, title_only=title_only):
            reporters.setdefault(ch, []).append(n)
    if reporters:
        lines.append('  subgraph OUT_["Slack の報告先"]')
        for ch in reporters:
            name = "Slack（チャンネル未記入）" if ch == "slack" else f"Slack #35;{ch}"
            lines.append(f'    ch_{_safe_id(ch)}{{{{"📣 {name}"}}}}')
        lines.append("  end")
        for ch, nodes in reporters.items():
            color, word = CHANNEL_STYLE.get(ch, ("#7c3aed", "合図"))
            for n in nodes:
                lines.append(f'  {_safe_id(n["id"])} -->|"{word}"| ch_{_safe_id(ch)}')
                link_styles.append(f"  linkStyle {link} stroke:{color},stroke-width:2px,stroke-dasharray:6 4")
                link += 1
    lines += link_styles
    lines += [
        "  classDef human fill:#fde7c8,stroke:#b8741a,color:#3b2405",
        "  classDef ai fill:#e3dcfb,stroke:#6b4fd8,color:#21124d",
        "  classDef prog fill:#d6ecfa,stroke:#2a7ab8,color:#0b2a40",
        "  classDef ext fill:#d9f2e2,stroke:#2f8f57,color:#0d3320",
        "  classDef unk fill:#eeeeee,stroke:#888888,color:#222222,stroke-dasharray:4 3",
        "  classDef start fill:#ccfbf1,stroke:#0f766e,color:#073b36,stroke-width:2px",
        "  classDef reportnode stroke-width:3px",
    ]
    if start and flow["nodes"]:
        lines.append("  class start_ start")
    for ch in reporters:
        color = CHANNEL_STYLE.get(ch, ("#7c3aed", ""))[0]
        lines.append(f"  style ch_{_safe_id(ch)} fill:#ffffff,stroke:{color},color:{color},stroke-width:2px")
    for cls in ACTOR_CLASS.values():
        ids = [_safe_id(n["id"]) for n in flow["nodes"] if ACTOR_CLASS.get(n["actor"], "unk") == cls]
        if ids:
            lines.append(f"  class {','.join(ids)} {cls}")
    rep_ids = sorted({_safe_id(n["id"]) for ns in reporters.values() for n in ns})
    if rep_ids:
        lines.append(f"  class {','.join(rep_ids)} reportnode")
    return "\n".join(lines) + "\n"


def build_plain_mermaid(flow: dict[str, Any], agent: dict[str, Any] | None = None) -> str:
    """人向けの図（社員ページの上の層）。平易な工程名・レーンの枠なし・通常の流れだけ。
    開始のきっかけ（▶）と合図・報告の出口（📣 Slack #チャンネル）は build_mermaid と同じ形・色。"""
    plain = {**flow, "nodes": [{**n, "title": plain_title(n), "_orig_title": n["title"]} for n in flow["nodes"]], "lanes": [{"id": "_", "title": ""}]}
    plain["nodes"] = [{**n, "lane": "_"} for n in plain["nodes"]]
    # 矢印の条件も人向けの言い換えがあればそれを使う
    plain["edges"] = [{**e, "condition": e.get("plain_condition") or e["condition"]} for e in flow["edges"]]
    when = (flow.get("plain") or {}).get("when") or []
    start_agent = {"trigger": "", "schedule": when[0]} if when else agent
    text = build_mermaid(plain, with_returns=False, agent=start_agent, lanes=False, title_limit=22)
    return text


def _safe_id(nid: str) -> str:
    return "n_" + re.sub(r"[^A-Za-z0-9_]", "_", nid)


# ---------------------------------------------------------------- prompt


def _bullets(items: list[str], empty: str) -> str:
    return "\n".join(f"  - {x}" for x in items) if items else f"  - {empty}"


def _edge_list(flow: dict[str, Any], kind: str) -> str:
    num = {n["id"]: n["number"] for n in flow["nodes"]}
    rows = []
    for e in flow["edges"]:
        if e["kind"] != kind:
            continue
        cond = e["condition"] or "条件未記入"
        extra = f"・{e['max_retry']}回まで・止める条件 {e['stop_condition']}" if kind == "retry" else ""
        rows.append(f"{num[e['from']]}→{num[e['to']]}（{cond}{extra}）")
    return " ／ ".join(rows) if rows else "なし"


def decision_lines(agent_id: str, *, own: bool = True, path: Path | None = None) -> list[str]:
    """「今回当てはめる、採用済みの基準」の行。読めた・0件・読取失敗・未取得を混ぜない。"""
    tail = "  基準なしとは扱わず、始める前に置き場と中身を私に確かめてください。"
    if not own:
        return ["- 今回当てはめる、採用済みの基準: **未取得**（あなたの判断ログの置き場を最初に確かめる）。", tail]
    p = path or DECISIONS_COPY
    if not p.is_file():
        return ["- 今回当てはめる、採用済みの基準: **未取得**（判断ログの写しがまだ無い。"
                "`python scripts/agent_decisions_sync.py` で作る）。", tail]
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["- 今回当てはめる、採用済みの基準: **読取失敗**（判断ログの写しが壊れている）。", tail]
    read_at = str(data.get("read_at") or "")[:16]
    if data.get("status") != "ok":
        return [f"- 今回当てはめる、採用済みの基準: **読取失敗**（{read_at}・{data.get('reason') or '理由不明'}）。", tail]
    items = (data.get("by_agent") or {}).get(str(agent_id)) or []
    stale = data.get("last_attempt") or {}
    note = (
        f"（{read_at} に読めた写し。その後 {str(stale.get('read_at') or '')[:16]} の読取は失敗）"
        if stale.get("status") == "read_failed" else f"（{read_at} に判断ログから読んだ写し）"
    )
    if not items:
        return [
            f"- 今回当てはめる、採用済みの基準: **0 件**{note}。読めた上で、この社員に採用済みの基準は無い。",
            "  始める前に最新を読み直す（`python scripts/agent_decisions_sync.py`）。読めなければ「読取失敗」と書き、0 件と混同しない。",
        ]
    ids = "・".join(f"#{x.get('decision_id')}（{x.get('decided_at')}・{x.get('surface')}）" for x in items)
    return [
        f"- 今回当てはめる、採用済みの基準: **{len(items)} 件**{note}: {ids}",
        f"  本文は公開の写しに入れていない。`python scripts/agent_decisions_sync.py --agent {agent_id} --show` で読む。",
        "  始める前に最新を読み直し、当てはめた decision_id と結果を記録する。取り消し・今回だけ・提案は基準にしない。",
    ]


def _guard_section(mode: str, agent_id: str, agent_path: str) -> str:
    head = (
        f"- 社員の登記簿（{HUB_REL}/agents_registry.yaml）に id「{agent_id}」があるか、"
        f"フォルダ {{{{paths.agent_hub}}}}/{agent_path} があるかを確かめる。\n"
        "  - どちらも無い → 新しく作る。ひな形づくりは、まず「何ができるか」だけ見せてから実行。\n"
        "  - どちらかがある → **差分だけ**。既存のファイルは上書きしない。足りない物だけ足し、\n"
        "    中身を変える時は差分を見せてから。別の社員として作らない。"
    )
    if mode == "diff":
        head += (
            f"\n- **この社員は既にいます（id {agent_id}・フォルダあり）。今回は差分モードです。**"
            "\n  フォルダを作り直さない・既存ファイルを上書きしない・番号を振り直さない。"
        )
    return head


def build_prompt(
    flow: dict[str, Any],
    agent: dict[str, Any],
    *,
    mode: str,
    profile: dict[str, str] | None,
    lane_id: str | None = None,
) -> str:
    """「社員を作る」プロンプト（ステップバイステップ）。profile=None は配布用（変数のまま）。

    lane_id を渡すと、そのレーンの工程だけのステップにする（長いフローを分けて貼る用）。
    """
    if mode == "stopped":
        raise FlowError("停止の社員にはプロンプトを出しません")
    aid = flow["agent_id"]
    name = str(agent.get("name") or "")
    agent_path = str(agent.get("path") or f"{aid}_{name}")
    fpath = flow["flow_json_path"]
    nodes = flow["nodes"]
    c = flow["counts"]
    first = nodes[0]
    last = nodes[-1]
    out: list[str] = []
    w = out.append

    w(f"# AI 社員づくりの伴走のお願い — {aid} {name}")
    w("")
    w(f"<!-- {SOURCE_NOTE} 生成: scripts/agent_builder_prompt.py（AI 不使用） -->")
    w("")
    if mode == "diff":
        w("下の業務フローどおりに動くよう、**既にいるこの社員を** 整えたいです（差分モード・作り直さない）。")
    else:
        w("下の業務フローどおりに動く AI 社員を作りたいです。")
    w("いきなり全部を自動にせず、簡単な所から1ステップずつ、私と一緒に進めてください。")
    w("この文は、作業フォルダ（{{paths.repo_root}}）を開いた状態で貼っています。")
    w("ファイルを触れない環境の場合は「設計の確認まで」と最初に言い、")
    w("「最初に出してほしい物」の⓪だけを返してください。")
    w("")
    w("---")
    w("")
    w("## 対象の業務フロー")
    w("")
    w(f"### {flow['title']}")
    w("")
    w(flow["purpose"])
    w("")
    state_ja = "本人確認済み" if flow["state"] == "confirmed" else "下書き（本人の確認前）"
    w(f"- 工程の正本: {fpath}（版 {flow['version']}・基準日 {flow['reference_date']}・状態 {state_ja}）")
    w(f"- 社員フォルダ: {{{{paths.agent_hub}}}}/{agent_path}")
    w(f"- 工程 {c['nodes']} 件・接続 {c['edges']} 件")
    ai_line = f"- 実行時に AI を呼ぶ工程: {c['runtime_ai']} 件（それ以外はプログラム・人・外部サービス）"
    if c["runtime_ai_unknown"]:
        ai_line += f"。**AI を呼ぶか未確認の工程が {c['runtime_ai_unknown']} 件**（確かめてから決める）"
    w(ai_line)
    if flow.get("source") and flow["source"].get("kind") == "flowforge":
        s = flow["source"]
        w(
            f"- 出どころ: FlowForge（読むだけの保管）flow {s.get('flow_id', '')}・"
            f"取得 {s.get('fetched_at', '')}。主体・入力・出力・成功／失敗は FlowForge に欄が無く「未確認／未記入」のまま。"
        )
    w("- 決まっている事:")
    w(_bullets(flow["decided"], "（flow.json に記載なし）"))
    w("- まだ確かめていない事（決まった事として扱わない）:")
    w(_bullets(flow["unconfirmed"], "（flow.json に記載なし。無いとは限らない）"))
    w("")
    w("---")
    w("")
    w(f"## 開始トリガー：{first['title']}")
    w("")
    w(f"- きっかけ: {first['trigger']}")
    w("  （合図の種類は4つ: 人が頼む／決まった時刻／何かが届いたら／見回って変化があったら）")
    w(f"- 起動する場所・道具: {first['executor']}")
    w("- 重なって起動した時・起動できなかった時の扱いを、作る前に確かめる（flow.json に無ければ聞く）。")
    w("")
    w("---")
    w("")
    step = 0
    for li, lane in enumerate(flow["lanes"], start=1):
        if lane_id and lane["id"] != lane_id:
            continue
        lane_nodes = [n for n in nodes if n["lane"] == lane["id"]]
        w(f"## {li}. {lane['title']}（{len(lane_nodes)} 工程）")
        w("")
        for idx, n in enumerate(lane_nodes, start=1):
            step += 1
            ai = {True: "呼ぶ", False: "呼ばない", None: "未確認"}[n["runtime_ai"]]
            arts = " ".join(
                f"{a['path']}（{a['kind']}）" if a["kind"] else a["path"] for a in n["artifacts"]
            ) or "（flow.json に記載なし）"
            w(f"### ステップ {step}／詳細{li}-{idx}. {n['actor']}：{n['title']}（工程 {n['number']}・ID {n['source_id']}）")
            w("")
            w(f"- 実行者・道具: {n['executor']}　／　実行時に AI を呼ぶ: {ai}")
            w(f"- きっかけ: {n['trigger']}")
            w(f"- 入力: {n['input']}")
            w(f"- やる事: {n['process']}")
            w(f"- 出力・保存先: {n['output']}")
            w(f"- 画面の反映先: {n['screen']}")
            w(f"- うまくいった: {n['success']}　／　一部だけ: {n['partial']}　／　だめだった時: {n['failure']}")
            w(f"- 人が確かめる事: {n['decision']}")
            w(f"- この工程で作る物: {arts}")
            w(f"- 今の状態: {n['implementation_raw']}（根拠: {n['evidence']}）")
            w(f"- 今回やる事: {STEP_ACTION[n['implementation']]}")
            if n["actor"] == "未確認":
                w("- 主体（人／AI／プログラム／外部サービス）が未確認。実行時に AI を呼ぶかを実物で確かめ、flow.json に書いてから進む。")
            w(
                "- **次へ進む条件**: 上の「うまくいった」を実際に確かめ、根拠（コマンドの結果・ログの場所・"
                "実行の番号）を PROGRESS.md に1行書く。確かめられない時は次へ進まず、足りない物を伝える。"
                "保存できた事と、画面に出た事は別々に確かめる。"
                + ("「未記入」の欄は、埋めてから確かめる（AI で埋めたふりをしない）。" if UNFILLED in (n["success"], n["input"], n["output"]) else "")
            )
            w("")
        w("---")
        w("")
    w(f"## 終了報告：{last['title']}")
    w("")
    w(f"- この flow.json での報告: {last['report']}")
    w("- 報告（やった事と結果。うまくいかなかった事も）: {{chat.kind}} の {{chat.channels.report}}")
    w("- 相談（私が決める事。材料と選択肢つき）: {{chat.channels.consult}}")
    w("- 不具合: {{chat.channels.ops}}")
    w("- {{chat.kind}} が「なし」の時は {{paths.reports}} にファイルで置く。")
    w("- スマホの1画面に収まる長さ。結論を先に。秘密の値と個人情報は載せない。")
    w("- 一部だけできた時は「どこまで済み・どこが未」を分けて書く。")
    w("")
    w("---")
    w("")
    w("## このフローについて（先に読んでほしい備考）")
    w("")
    w("- このフローはたたき台です。作りながら気づいた事は、相談して直します。")
    w(f"  直す時は同じ工程の番号と ID のまま、{fpath} の差分として見せてください。")
    w("- つながり方:")
    w(f"  - ふつうの流れ: {_edge_list(flow, 'normal')}")
    w(f"  - 分かれ道: {_edge_list(flow, 'branch')}")
    w(f"  - 今回のやり直し: {_edge_list(flow, 'retry')}")
    w(f"  - 次回からの基準へ: {_edge_list(flow, 'next_run')}")
    w("  - 条件の無い繰り返しや、自動の承認は足さないでください。")
    w("- 判断の記録: 事項・AI の案・私の選択・私が述べた理由・対象・今回だけ／次回から・")
    w("  期限／取消／改定・実行の番号。理由を AI が補って書かない。決めていない事を採用扱いにしない。")
    for line in decision_lines(aid, own=profile is not None):
        w(line)
    w("- この図の分類名（AI・ツールなど）だけを根拠に、確かめていない接続や新しい仕組みを前提にしないでください。")
    w("")
    w("---")
    w("")
    w("## 進め方の方針（守ってほしい事）")
    w("")
    w("### 大原則: 返事は短く")
    w("- チャットの返事は要点だけ。長くなる中身はファイルに書き、場所を伝える。")
    w("- おすすめは1つに絞り、理由を1行で。")
    w("- 私へのお願いは、私にしかできない事だけを番号付きで。")
    w("")
    w("### 1. 既にある物を先に使う")
    w(f"- 最初に、リポ直下の AGENTS.md、{{{{paths.agent_hub}}}}/CLAUDE.md、共通ルールの入口、{fpath} を読む。")
    w("- 既にあるスクリプト・つながっている連携・定額の枠を先に使う。")
    w("  従量課金の AI API や新しい定期実行の仕組みを、断りなく必須にしない。")
    w("- 私と決めた運用（保存先・報告先・権限・判断の流れ）を、一般的な案内より優先する。")
    w("")
    w("### 2. 既にいる社員を作り直さない（ガード）")
    w(_guard_section(mode, aid, agent_path))
    w("")
    w("### 3. 段階的に")
    w("- 見る・取り出すだけ → 小さく作る → うまくいかない場面を確かめる → 了承された範囲で本番、の順。")
    w("  定期実行は、手で1回動かして成功してから。")
    w("- 工程は番号順に1つずつ。「次へ進む条件」を満たしてから次へ。")
    w("- 同じ工程のやり直しは2回まで。3回目は止めて相談する。")
    w("")
    w("### 4. 環境")
    w("- 勝手に入れない・消さない。入れる必要がある時は、何を・なぜ・どこに、を先に言う。")
    w("- config/profile.yaml を読む。無い・読めない時は止まって知らせる（値を推測しない）。")
    w("- 秘密（パスワード・鍵）をチャット・ファイル・ログに出さない。鍵は名前だけ書く（値は {{secrets.kind}}）。")
    w("  ログインや二段階認証の入力は、私が自分でやる。")
    w("")
    w("### 5. 人が確かめる3つ")
    w("- お金が動く（支払い・購入・契約・送金・課金の変更）")
    w("- 外に出す（送信・投稿・申し込み・公開）")
    w("- 消すと戻せない（削除・上書き）")
    w("この3つは、今回はっきり了承した範囲だけ。迷ったら止まって聞く。")
    w("社員の状態（候補→設計中→運用確認→運用）も、私の了承があるまで上げない。")
    w("")
    w("### 6. 動いたかの確かめ")
    w("- 「できた」で終わらせず、受け入れ条件を1つずつ確かめる:")
    for a in flow["acceptance"]:
        w(f"  - [ ] {a}")
    w("  - [ ] 重ねて起動しても二重に処理しない")
    w("  - [ ] 失敗した時に黙って止まらない（報告先に1行出る）")
    w(f"  - [ ] {fpath} の「今の状態」が実物に合っている")
    w("")
    w("### 7. 進み具合と書類")
    w("- フォルダは共通の型（AGENTS.md・CLAUDE.md・README.md・TASK.md・PROGRESS.md・flow.md・")
    w("  flow.json・config・input・output・scripts・tests・logs・.env.example）。差分モードでは足りない物だけ。")
    if mode != "diff":
        w("- 新しいフォルダは手で作らず、ひな形のスクリプトで作る（既定は見るだけ。既にあるフォルダは触らない）:")
        w(f"  `python scripts/agent_scaffold.py --agent {aid} --name <社員名> --room <室のフォルダ> --flow <flow.json>`")
        w("  → 作る物の一覧を私に見せ、了承後に `--write` を付けて書く。registry への追記は別に了承を取る。")
    w("- CLAUDE.md に書く事: 役割・動き出す合図・実行権限・報告先・成果物の置き場・手順・直した記録。")
    w("- 直した中身は、チャットだけで終わらせず指示書（CLAUDE.md）に書き足す（次回から効かせる）。")
    w("- 人がやる工程には、人向けの手順書を1枚ずつ。")
    w("- ダッシュボードの社員ページに出す人向けの言い換えを flow.json に書く: `plain`（1文・いつ動く・何を見る・")
    w("  何を出す・本人が決める所）と各工程の `plain_title`（平易な動詞で20字まで）。ファイル名・スクリプト名・ID は入れない。")
    w("  矢印の条件に技術の名前が入る時は、その線に `plain_condition`（平易な言葉の条件）も書く。まとまりの名前は `lanes[].plain_title`。")
    w("  事実は CLAUDE.md・flow.json の根拠にある事だけ、分からない欄は空のまま。")
    w(f"  決まり: {{{{paths.agent_hub}}}}/社員ビルダー/社員ページの見せ方の決まり.md（画面の部品は社員ごとに作らない）。")
    w("")
    w("---")
    w("")
    w("## 環境別の補足（自分に当てはまる所だけ読んでください）")
    w("")
    w("- **フォルダを直接触れる AI（Claude Code・Codex・Cursor など）**: 上のとおり進める。")
    w("  作業は本体のフォルダではなく、作業用の写し（worktree）で。変更は PR にまとめる。")
    w("- **Orca の工兵として動く時**: 着手時に作業ロックを取り、TASK.md に依頼・完了条件・実行者を書く。")
    w("  進み具合は項目のメモへ。振り分けの決まりは共通ルールに従う。")
    w("- **フォルダを触れない AI（チャットだけ）**: ⓪と①まで。実装は、触れる AI に引き継ぐ文を作る。")
    w("")
    w("---")
    w("")
    w("## 最初に出してほしい物")
    w("")
    w("### ⓪ 環境と既存の確認（5〜7行）")
    w("- 使える道具とつながっている連携／読めた物・読めなかった物")
    w(f"- ガードの結果（新しく作る／差分だけ）。この生成器の判定: {'差分だけ' if mode == 'diff' else '新しく作る'}")
    w("- profile と採用済みの基準が読めたか")
    w("")
    w("### ① 段階の道筋（3〜4段。各1行）")
    w("")
    w("### ② 「まずはこれを進めましょう」")
    w("- 最初に作る物1つと、その完了条件")
    w("- 私へのお願い（あれば・番号付き）")
    w("")
    w("終わる時は、変えた物／確かめた結果／まだの物・確かめていない物／次の一手、を短く。")
    w("設計しただけ・作った・本番で動いている、を混ぜて書かないでください。")
    if lane_id:
        li = next(i for i, l in enumerate(flow["lanes"], start=1) if l["id"] == lane_id)
        lane_note = (
            f"> **このプロンプトはレーン {li}「{flow['lanes'][li - 1]['title']}」の工程だけです**"
            f"（全 {len(flow['lanes'])} レーン）。他のレーンは、このレーンが終わってから別に貼ります。"
            "つながり（備考）には他のレーンの工程番号も出てきますが、今回は触らないでください。\n"
        )
        out.insert(2, lane_note)
    text = "\n".join(out) + "\n"
    if len(text) > LONG_PROMPT_CHARS:
        long_note = (
            f"> **長いプロンプトです（約 {len(text) // 1000 + 1},000 字・{flow['counts']['nodes']} 工程）。"
            "最初は一番下の「最初に出してほしい物」（⓪〜②）だけを返してください。**"
            "工程の実装は、私が「次へ」と言ってから1レーンずつ進めます。"
            "画面の「レーンを選ぶ」で、レーンごとに分けたプロンプトも出せます。\n"
        )
        out.insert(2, long_note)
        text = "\n".join(out) + "\n"
    return fill_vars(text, profile)


# ---------------------------------------------------------------- いけともさんの原文の型へ差し込む値（2026-12-06）
#
# 原文（受講者に配られたプロンプトの型）はこの公開リポに置かない。Supabase の agent_prompt_templates にだけ置き、
# ダッシュボードがログイン後にサーバー側で読んで、ここで作る「社員の値」と「この家の追加」を差し込む
# （apps/jarvis-dashboard/lib/iketomoPrompt.ts）。ここで作る物は全部この家の自作・社員のデータだけ。
IKETOMO_SOURCE_LINE = "いけともさんのプロンプトを元にしています（受講者向け）"
IKETOMO_HOUSE_HEADING = "## この家の追加（いけともさんの原文には無い部分。この家の決まり）"
_EMPTY_VALUES = {"", UNFILLED, "なし", "—", "-"}


def _filled(v: str) -> bool:
    return str(v or "").strip() not in _EMPTY_VALUES


def _iketomo_node_lines(n: dict[str, Any]) -> list[str]:
    """工程1つ分の「・」行（FlowForge の説明欄に当たる所）。値は flow.json のまま。"""
    lines = [f"・実行者・道具：{n['executor']}"]
    if _filled(n["process"]):
        lines.append(f"・{n['process']}")
    for key, label in (("input", "入力"), ("output", "出力・保存先"), ("screen", "画面の反映先"), ("report", "報告")):
        if _filled(n[key]):
            lines.append(f"・{label}：{n[key]}")
    ok = [f"{label}：{n[key]}" for key, label in (("success", "うまくいった"), ("partial", "一部だけ"), ("failure", "だめだった時")) if _filled(n[key])]
    if ok:
        lines.append("・" + "／".join(ok))
    if _filled(n["decision"]):
        lines.append(f"・人が確かめる事：{n['decision']}")
    lines.append(f"・【{n['implementation_raw'] or n['implementation']}】{STEP_ACTION[n['implementation']]}")
    return lines


def build_iketomo_house(flow: dict[str, Any], agent: dict[str, Any], *, mode: str, profile: dict[str, str] | None) -> str:
    """原文の後ろに足す「この家の追加」。flow.json を直す時の決まり・欄A/B・review_log・ガードなど、原文に無い所だけ。"""
    aid = flow["agent_id"]
    name = str(agent.get("name") or "")
    agent_path = str(agent.get("path") or f"{aid}_{name}")
    fpath = flow["flow_json_path"]
    who = owner_label(profile)
    state_ja = "本人確認済み" if flow["state"] == "confirmed" else "下書き（本人の確認前）"
    out: list[str] = []
    w = out.append
    w(IKETOMO_HOUSE_HEADING)
    w("")
    w(f"上の原文の進め方に従ったうえで、この家では次も守ってください。食い違う時はこちらを優先します。")
    w("")
    w("### 正本と既にある物")
    w(f"- 工程の正本: {fpath}（版 {flow['version']}・基準日 {flow['reference_date']}・状態 {state_ja}）")
    w(f"- 社員フォルダ: {{{{paths.agent_hub}}}}/{agent_path}")
    w(f"- 最初に、リポ直下の AGENTS.md、{{{{paths.agent_hub}}}}/CLAUDE.md、共通ルールの入口、{fpath} を読む。")
    w("- 既にあるスクリプト・つながっている連携・定額の枠を先に使う。従量課金の AI API や新しい定期実行の仕組みを、断りなく必須にしない。")
    w("- 決まっている事:")
    w(_bullets(flow["decided"], "（flow.json に記載なし）"))
    w("- まだ確かめていない事（決まった事として扱わない）:")
    w(_bullets(flow["unconfirmed"], "（flow.json に記載なし。無いとは限らない）"))
    w("")
    w("### 既にいる社員を作り直さない（ガード）")
    w(_guard_section(mode, aid, agent_path))
    if mode != "diff":
        w(f"- 新しいフォルダは手で作らず `python scripts/agent_scaffold.py --agent {aid} --name <社員名> --room <室のフォルダ> --flow <flow.json>` で作る（既定は見るだけ。了承後に `--write`）。")
    w("")
    w("### flow.json を直す時の決まり")
    w(f"- 直す時は同じ工程の番号と ID のまま、{fpath} の差分として見せる。推測で埋めない。未確認は未確認のまま残す。")
    w("- つながり方:")
    w(f"  - ふつうの流れ: {_edge_list(flow, 'normal')}")
    w(f"  - 分かれ道: {_edge_list(flow, 'branch')}")
    w(f"  - 今回のやり直し: {_edge_list(flow, 'retry')}")
    w(f"  - 次回からの基準へ: {_edge_list(flow, 'next_run')}")
    w("  - 条件の無い繰り返しや、自動の承認は足さない。")
    w(f"- 直したら flow.json の review_log に1行足す: date（日付）・change（何を直したか）・decided_by（誰の決定で）・why（なぜ。どの点検と{who}の気づきから。理由を AI が補って書かない）。室の台帳はここから週1で自動で作る（手で書かない）。")
    w("- 直した後は `python scripts/agent_builder_prompt.py --export` で画面の写しも更新し、PR にまとめる（マージすると社員ページの図が変わる）。")
    w(f"- 社員ページの欄A（点検の結果）・欄B（{who}の思った事）から作る「直す依頼文」が届いたら、指摘ごとに 直す／直さない（理由）／本人に聞く を表で見せてから直す。")
    w("- 社員ページの人向けの言い換え（`plain`・各工程の `plain_title` など）も flow.json に書く。ファイル名・スクリプト名・ID は入れない。")
    w(f"  決まり: {{{{paths.agent_hub}}}}/社員ビルダー/社員ページの見せ方の決まり.md")
    w("")
    w("### 判断の記録")
    w("- 事項・AI の案・私の選択・私が述べた理由・対象・今回だけ／次回から・期限／取消／改定・実行の番号。理由を AI が補って書かない。決めていない事を採用扱いにしない。")
    for line in decision_lines(aid, own=profile is not None):
        w(line)
    w("")
    w("### 人が確かめる3つ")
    w("- お金が動く・外に出す・消すと戻せない、の3つは、今回はっきり了承した範囲だけ。迷ったら止まって聞く。")
    w("- 社員の状態（候補→設計中→運用確認→運用）も、私の了承があるまで上げない。")
    w("- 秘密（パスワード・鍵）をチャット・ファイル・ログに出さない。鍵は名前だけ書く（値は {{secrets.kind}}）。")
    w("")
    w("### 動いたかの確かめ")
    for a in flow["acceptance"]:
        w(f"- [ ] {a}")
    w("- [ ] 重ねて起動しても二重に処理しない")
    w("- [ ] 失敗した時に黙って止まらない（報告先に1行出る）")
    w(f"- [ ] {fpath} の「今の状態」が実物に合っている。根拠（コマンドの結果・ログの場所・実行の番号）を PROGRESS.md に1行。保存できた事と画面に出た事は別々に確かめる")
    w("")
    w("### 報告先（この家）")
    w("- 報告: {{chat.kind}} の {{chat.channels.report}}／相談: {{chat.channels.consult}}／不具合: {{chat.channels.ops}}（スマホの1画面・結論を先に）")
    w("- Orca の工兵として動く時は、作業用の写し（worktree）で進め、変更は PR にまとめる。")
    w("- 終わる時は、変えた物／確かめた結果／まだの物・確かめていない物／次の一手、を短く。設計しただけ・作った・本番で動いている、を混ぜない。")
    return fill_vars("\n".join(out) + "\n", profile)


def build_iketomo_parts(flow: dict[str, Any], agent: dict[str, Any], *, mode: str, profile: dict[str, str]) -> dict[str, Any]:
    """原文の型の差し込み口に入れる値（自分用だけ）。原文の言い回しはここに持たない。"""
    nodes = flow["nodes"]
    first, last = nodes[0], nodes[-1]
    kind = str(first.get("trigger") or "").strip() or UNFILLED
    return {
        "vars": {
            "flow_title": f"{flow['agent_id']} {agent.get('name', '')} — {flow['title']}",
            "purpose": flow["purpose"],
            "trigger_title": first["title"],
            "trigger_kind": kind,
            "trigger_place": first["executor"],
            "trigger_detail": f"工程 {first['number']}（ID {first['source_id']}）から始まる。重なって起動した時・起動できなかった時の扱いは、作る前に確かめる。",
            "report_title": last["title"],
            "report_to": last["report"] if _filled(last["report"]) else fill_vars("{{chat.kind}} の {{chat.channels.report}}", profile),
            "report_detail": f"工程 {last['number']}（ID {last['source_id']}）で終わる。うまくいかなかった事も必ず知らせる。",
        },
        "nodes": [
            {"number": n["number"], "actor": n["actor"], "title": n["title"], "lines": _iketomo_node_lines(n)}
            for n in nodes
        ],
        "house": build_iketomo_house(flow, agent, mode=mode, profile=profile),
        "source_line": IKETOMO_SOURCE_LINE,
    }


def build_node_fix_prompt(flow: dict[str, Any], agent: dict[str, Any], node: dict[str, Any]) -> str:
    """「この工程を直す」短い依頼文。"""
    return (
        f"{flow['agent_id']} {agent.get('name', '')} の工程 {node['number']}「{node['title']}」"
        f"（ID {node['source_id']}）を直したいです。\n"
        f"正本は {flow['flow_json_path']} です。まず今の中身（入力・やる事・出力・うまくいった時／だめだった時・"
        "つながり）を短く見せてください。これから直したい所を話します。\n"
        "flow.json の差分の案と、前後の工程への影響を一緒に出し、おすすめを1つ示してください。\n"
        "工程の番号と ID は変えない。直した後は scripts/agent_builder_prompt.py --export でダッシュの写しも更新し、PR にまとめる。\n"
    )


# 点検で見てほしい所（短い名前, 依頼文に入れる文）。画面の「指示の概要」と依頼文の全文を同じ表から作る（ずれないように）
REVIEW_POINTS: list[tuple[str, str]] = [
    ("主体の取り違え", "実行時に AI を呼ばない工程が「AI」になっていないか（AI が書いたコードでも、動く時に AI を呼ばなければプログラム）"),
    ("抜け", "開始のきっかけ・終了の報告・失敗した時の行き先が全部あるか。どこにもつながらない工程"),
    ("成功／一部／失敗の定義", "確かめられる形か（観測できる物で書いてあるか）。保存できた事と画面に出た事を分けているか"),
    ("戻り", "今回のやり直し（retry）に回数の上限と止める条件があるか。次回の基準（next_run）は本人が採用した物だけか"),
    ("人が確かめる3つ", "（お金・外に出す・消す）が、人の工程を通るか。自動の承認が入っていないか"),
    ("1体の大きさ", "アルバイト1人分を超えていないか（分けた方がよいなら案を1つ）"),
]
# 返し方（短い名前, 依頼文に入れる文）
REVIEW_REPLY: list[tuple[str, str]] = [
    ("指摘は最大7件", "指摘は最大7件。各1〜2行で「工程番号・ID／何が問題か／flow.json をどう直すか（欄名と新しい値の案）」"),
    ("いちばん効く1件に★", "いちばん効く1件に「★」"),
    ("分からない所は「未確認」", "分からない所は「未確認」と書き、推測で埋めない"),
    ("最後に はい／直してから", "最後に「このまま実装に進めてよいか」を はい／直してから のどちらかで1行"),
]
# 画面の欄から差し込む場所（ブラウザの中で置き換えるだけ。どこにも送らない・保存しない）
SLOT_REVIEW_RESULT = "[[点検の結果をここに貼る]]"
SLOT_OWNER_NOTES = "[[思った事をここに書く（無ければ「なし」）]]"
# 点検して直す往復の手順（画面・README・workflow-review で同じ文を使う）
REVIEW_LOOP_STEPS = [
    "「点検を頼む文」をコピーして、外の AI（チャッピーなど）に貼る。思った事があれば、先に欄に書いておく",
    "返ってきた指摘を欄に貼り、「直す依頼文」をコピーして Claude Code（大佐か隊長のチャット）に貼る",
    "AI が flow.json の差分を作り、PR で反映する。マージされると、このページの図が変わり、見直しの履歴に1行残る",
    "もう一度 1 で点検する。「はい」が出たら次の段（実装・運用確認）へ",
]
REVIEW_LOOP_LIMIT = "往復は2回までが目安。3回目でも「直してから」なら、大佐へ相談する。"


def owner_label(profile: dict[str, str] | None) -> str:
    """依頼文の中での本人の呼び名。profile に無ければ「本人」（個人の値を直書きしない）"""
    return (profile or {}).get("owner.display_name") or "本人"


def build_review_prompt(flow: dict[str, Any], agent: dict[str, Any], profile: dict[str, str] | None) -> str:
    """チャッピー（ChatGPT／Codex）に flow.json を点検してもらう依頼文。磨き上げを別の目に任せ、総消費を抑える。

    2026-12-06 松野さん決定: 確認先を FlowForge から flow.json に変える（FlowForge は読むだけの保管）。
    """
    c = flow["counts"]
    points = "".join(f"{i}. {name}: {body}\n" if not body.startswith("（") else f"{i}. {name}{body}\n" for i, (name, body) in enumerate(REVIEW_POINTS, 1))
    reply = "".join(f"- {body}\n" for _, body in REVIEW_REPLY)
    text = (
        f"# flow.json の点検のお願い — {flow['agent_id']} {agent.get('name', '')}\n\n"
        "あなたは業務フローの点検役です。下の flow.json（AI 社員の工程の正本）を読み、"
        "直した方がよい所だけを返してください。書き換えはしないでください（直すのは別の AI が会話で行います）。\n\n"
        f"- 読む物: {{{{repo.raw_base}}}}/{flow['flow_json_path']}\n"
        "  （読めない環境なら、私が中身を貼ります。読めたふりをしないでください）\n"
        f"- 工程 {c['nodes']} 件・接続 {c['edges']} 件・状態 {flow['state']}・版 {flow['version']}\n"
        f"- 主体が未確認の工程 {c['actor_unconfirmed']} 件・入力／出力／成功／失敗に未記入がある工程 {c['unfilled_nodes']} 件\n\n"
        "## 見てほしい所（この順で）\n"
        f"{points}\n"
        "## 返し方（1往復で終える）\n"
        f"{reply}\n"
        "返ってきた指摘は、私が Claude Code に貼って flow.json の差分にします（PR で反映）。\n"
    )
    return fill_vars(text, profile)


def build_review_owner_block(profile: dict[str, str] | None) -> str:
    """点検の依頼文に足す「本人の気づき」。画面の欄に書いた時だけ、依頼文の末尾に付ける。"""
    return (
        f"\n## {owner_label(profile)}の気づき（この点も点検してください）\n"
        f"{SLOT_OWNER_NOTES}\n"
        "上の気づきが妥当か・flow.json のどこをどう直すとよいかも、指摘の中に入れてください（7件の内数）。\n"
    )


def build_fix_request(flow: dict[str, Any], agent: dict[str, Any], profile: dict[str, str] | None) -> str:
    """点検の結果と本人の気づきから「flow.json を直す依頼文」を作るひな形。貼る所は SLOT_* のまま出す（画面が差し込む）。"""
    who = owner_label(profile)
    return (
        f"# flow.json を直す依頼 — {flow['agent_id']} {agent.get('name', '')}\n\n"
        f"正本: {flow['flow_json_path']}\n"
        f"外の AI の点検の結果と、{who}の思った事をもとに、flow.json を直してください。\n\n"
        "## 【点検の結果】（点検した AI と日付も書く）\n"
        f"{SLOT_REVIEW_RESULT}\n\n"
        f"## 【{who}の思った事】\n"
        f"{SLOT_OWNER_NOTES}\n\n"
        "## 直す時の決まり\n"
        "- まず指摘ごとに「直す／直さない（理由）／本人に聞く」を表で見せ、flow.json の差分の案と、おすすめを1つ出す\n"
        "- 工程の番号と ID は変えない。推測で埋めない。未確認は未確認のまま残す\n"
        "- 人が確かめる3つ（お金・外に出す・消す）は、人の工程を通す。自動の承認を足さない\n"
        "- 次回の基準（next_run）にするのは、本人が採用した物だけ。提案・見送り・未判断は基準にしない\n"
        "- review_log に1行足す: date（日付）・change（何を）・decided_by（誰の決定で）・why（なぜ。どの点検と本人の気づきから。理由を AI が補って書かない）。室の台帳は自動\n"
        "- 直した後は scripts/agent_builder_prompt.py --export で画面の写しも更新し、PR にまとめる（マージすると画面の図が変わる）\n"
    )


def build_prompt_summaries(flow: dict[str, Any], agent: dict[str, Any], mode: str, profile: dict[str, str] | None) -> dict[str, Any]:
    """画面に出す「この依頼文で頼んでいること」。全文と同じ表から作る（概要と全文がずれないように）。"""
    who = owner_label(profile)
    return {
        "review": {
            "title": "この依頼文で頼んでいること",
            "rows": [
                {"label": "読む物", "items": [f"この社員の flow.json（{flow['agent_id']} {agent.get('name', '')}・工程 {flow['counts']['nodes']} 件）。書き換えはさせない"]},
                {"label": "見る所 6つ", "items": [name for name, _ in REVIEW_POINTS]},
                {"label": "返し方", "items": [name for name, _ in REVIEW_REPLY]},
            ],
        },
        "fix": {
            "title": "この依頼文で頼んでいること",
            "rows": [
                {"label": "渡す物", "items": ["外の AI の点検の結果", f"{who}の思った事"]},
                {"label": "頼む事", "items": ["指摘ごとに 直す／直さない／本人に聞く を表で見せる", "flow.json の差分の案と、おすすめを1つ", "PR で反映し、見直しの履歴に1行残す"]},
                {"label": "決まり", "items": ["工程の番号と ID は変えない", "推測で埋めない（未確認は未確認のまま）", "お金・外に出す・消す は人の工程を通す", "次回の基準は本人が採用した物だけ"]},
            ],
        },
        "own": {
            "title": "このプロンプトで頼んでいること",
            "rows": [
                {"label": "読む物", "items": ["この社員の flow.json と社員フォルダの決まり"]},
                {
                    "label": "頼む事",
                    "items": (
                        ["既にいる社員なので作り直さない", "足りない所だけを差分で整える（既存のファイルは上書きしない）"]
                        if mode == "diff"
                        else ["先に「何ができるか」を見せる", "了承の後に社員フォルダを作る"]
                    ),
                },
                {"label": "決まり", "items": ["まだ確かめていない所は一覧で出す", "お金・外に出す・消す は人の了承まで実行しない"]},
            ],
        },
        # いけともさんの原文の型が読めた時に出す概要（読めない時は上の own）。文は自作の要約で、原文は写さない
        "own_iketomo": {
            "title": "このプロンプトで頼んでいること",
            "rows": [
                {"label": "元にした物", "items": ["いけともさんの伴走依頼プロンプト（FlowForge・受講者向け）に、この社員の工程を差し込んだ物"]},
                {"label": "頼む事", "items": ["簡単な所から段階的に、一緒に進める", "おすすめは1つに絞り、理由をやさしく", "私へのお願いは番号付きの TODO で"]},
                {"label": "最初に出す物", "items": ["⓪ 環境と連携の確認（5〜7行）", "① 段階的ロードマップ", "② まずはこれを進めましょう"]},
                {
                    "label": "この家の追加",
                    "items": (
                        ["既にいる社員なので作り直さない（差分だけ）"] if mode == "diff" else ["フォルダはひな形のスクリプトで、見せてから作る"]
                    )
                    + ["flow.json の番号と ID は変えない・直したら review_log に1行", "お金・外に出す・消す は人の了承まで実行しない"],
                },
            ],
        },
        "loop": {"steps": REVIEW_LOOP_STEPS, "limit": REVIEW_LOOP_LIMIT},
        "slots": {"review_result": SLOT_REVIEW_RESULT, "owner_notes": SLOT_OWNER_NOTES},
        "owner_label": who,
    }


def build_links(flow: dict[str, Any], agent: dict[str, Any], profile: dict[str, str]) -> dict[str, str]:
    """直す時に読む正本（GitHub の表示リンク）。リポの場所は profile の repo.web_base から（直書きしない）。"""
    base = profile.get("repo.web_base", "")
    if not base:
        return {}
    folder = f"{HUB_REL}/{agent.get('path', '')}"
    return {
        "CLAUDE.md": f"{base}/{folder}/CLAUDE.md",
        "TASK.md": f"{base}/{folder}/TASK.md",
        "flow.md": f"{base}/{folder}/flow.md",
        "flow.json": f"{base}/{flow['flow_json_path']}",
        "62_ボット共通ルール入口": f"{base}/{HUB_REL}/62_ボット共通ルール入口_20261123.md",
        "社員ビルダーの手順": f"{base}/{HUB_REL}/社員ビルダー/README.md",
    }


# ---------------------------------------------------------------- export


def build_payload(
    agent_id: str,
    registry: dict[str, Any],
    profile_vals: dict[str, str],
    hub: Path = HUB,
) -> dict[str, Any] | None:
    flow = load_flow(agent_id, registry, hub)
    if flow is None:
        return None
    agent = (registry.get("agents") or {}).get(agent_id) or {}
    mode = build_mode(agent_id, registry, hub)
    payload: dict[str, Any] = {
        "generated_by": "scripts/agent_builder_prompt.py",
        "source_note": SOURCE_NOTE,
        "mode": mode,
        "flow": flow,
        "mermaid": {
            "normal": build_mermaid(flow, with_returns=False, agent=agent),
            "all": build_mermaid(flow, with_returns=True, agent=agent),
            "plain": build_plain_mermaid(flow, agent),
        },
        # 工程ごとの合図・報告の出口（図と工程表で同じ物を使う）
        "node_channels": {n["id"]: node_report_channels(n) for n in flow["nodes"] if node_report_channels(n)},
        "prompts": None,
        "node_fix_prompts": {},
        "links": build_links(flow, agent, profile_vals),
    }
    if mode != "stopped":
        payload["prompts"] = {
            "own": build_prompt(flow, agent, mode=mode, profile=profile_vals),
            "share": build_prompt(flow, agent, mode=mode, profile=None),
            "review": build_review_prompt(flow, agent, profile_vals),
            # 点検して直す往復（2026-12-06）: 本人の気づきを足す文・直す依頼のひな形・画面に出す概要
            "review_owner_block": build_review_owner_block(profile_vals),
            "fix_request": build_fix_request(flow, agent, profile_vals),
            "summaries": build_prompt_summaries(flow, agent, mode, profile_vals),
            # いけともさんの原文の型へ差し込む値（型そのものは Supabase。配布用 share は自作の文のまま）
            "iketomo": build_iketomo_parts(flow, agent, mode=mode, profile=profile_vals),
            # レーン単位（自分用だけ。レーンが2つ以上の時）
            "lanes": (
                {l["id"]: build_prompt(flow, agent, mode=mode, profile=profile_vals, lane_id=l["id"]) for l in flow["lanes"]}
                if len(flow["lanes"]) > 1 else {}
            ),
        }
        payload["node_fix_prompts"] = {
            n["id"]: build_node_fix_prompt(flow, agent, n) for n in flow["nodes"]
        }
    return payload


INDEX_HEADER = (
    "// 生成物（手で直さない）: python scripts/agent_builder_prompt.py --export\n"
    "// 正本は各社員フォルダの flow.json。ここは画面用の写し。\n"
)


INSTALL_ITEMS = [
    ("Git・GitHub のアカウント", "必須", "工程の正本（flow.json）と社員フォルダの置き場"),
    ("AI のコーディング道具（Claude Code など1つ）", "必須", "「社員を作る」プロンプトの実行先"),
    ("Python 3", "必須", "プロンプト生成・検査・社員のスクリプト"),
    ("gh コマンド", "推奨", "PR を出す"),
    ("Node.js", "画面を使う人だけ", "このダッシュボード"),
    ("Vercel のアカウント", "画面を外から見る人だけ", "公開（自分の PC で見るなら不要）"),
    ("Slack と Webhook", "報告を Slack に出す人だけ", "報告の出口（無ければファイルに置く）"),
    ("Todoist", "使う人だけ", "タスクの台帳"),
    ("Supabase", "DB を使う社員を入れる人だけ", "データ保存"),
    ("1Password CLI", "任意", "秘密の置き場（.env でも可）"),
    ("Orca", "任意", "複数 AI の振り分け（無くても動く）"),
]


def build_builder_info(profile_vals: dict[str, str]) -> dict[str, Any]:
    """「この仕組みを自分の PC に入れるには」画面用。profile の見本と聞き取りプロンプトの写し。"""
    hearing = HEARING_PROMPT.read_text(encoding="utf-8") if HEARING_PROMPT.is_file() else ""
    return {
        "generated_by": "scripts/agent_builder_prompt.py",
        "source_note": SOURCE_NOTE,
        "install": [{"name": a, "need": b, "why": c} for a, b, c in INSTALL_ITEMS],
        "profile_example": PROFILE_EXAMPLE.read_text(encoding="utf-8"),
        "hearing_prompt": hearing,
        "profile": {k: v for k, v in profile_vals.items() if k.startswith(("chat.", "paths.agent_hub", "repo."))},
    }


def render_index_ts(ids: list[str]) -> str:
    lines = [INDEX_HEADER, 'import type { AgentBuilderInfo, AgentFlowPayload } from "@/lib/agentFlow";', 'import builder from "./builder.json";']
    for aid in ids:
        lines.append(f'import f{_ts_ident(aid)} from "./{aid}.json";')
    lines.append("")
    lines.append("export const AGENT_FLOWS: Record<string, AgentFlowPayload> = {")
    for aid in ids:
        lines.append(f'  "{aid}": f{_ts_ident(aid)} as unknown as AgentFlowPayload,')
    lines.append("};")
    lines.append("")
    lines.append("export const AGENT_BUILDER = builder as unknown as AgentBuilderInfo;")
    return "\n".join(lines) + "\n"


def _ts_ident(aid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", aid)


def export_dashboard(
    *,
    check: bool = False,
    registry: dict[str, Any] | None = None,
    out_dir: Path = DASH_FLOWS,
    hub: Path = HUB,
) -> bool:
    """flow.json のある社員だけ data/agentFlows/<id>.json と index.ts を作る。check=True は比べるだけ。"""
    reg = registry if registry is not None else load_registry()
    vals = flatten_profile(load_profile(PROFILE_EXAMPLE))
    files: dict[str, str] = {}
    ids: list[str] = []
    for aid in sorted((reg.get("agents") or {}).keys(), key=str):
        payload = build_payload(str(aid), reg, vals, hub)
        if payload is None:
            continue
        ids.append(str(aid))
        files[f"{aid}.json"] = json.dumps(payload, ensure_ascii=False, indent=1) + "\n"
    files["index.ts"] = render_index_ts(ids)
    files["builder.json"] = json.dumps(build_builder_info(vals), ensure_ascii=False, indent=1) + "\n"
    existing = {p.name for p in out_dir.glob("*")} if out_dir.is_dir() else set()
    stale = sorted(existing - set(files))
    if check:
        same = not stale and all(
            (out_dir / name).is_file() and (out_dir / name).read_text(encoding="utf-8") == body
            for name, body in files.items()
        )
        print(("  ✓" if same else "  ✗") + f" agentFlows（{len(ids)} 社員）は flow.json と" + ("一致" if same else "ずれています → --export"))
        return same
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        (out_dir / name).write_text(body, encoding="utf-8")
    for name in stale:
        (out_dir / name).unlink()
    print(f"  agentFlows: {out_dir.relative_to(REPO) if out_dir.is_relative_to(REPO) else out_dir} ({', '.join(ids) or 'なし'})")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", help="社員 id（例 613）")
    ap.add_argument("--mode", choices=("own", "share"), default="own")
    ap.add_argument("--lane", help="このレーン id の工程だけのプロンプトにする（長いフローを分けて貼る）")
    ap.add_argument("--profile", type=Path, help="profile.yaml（既定は config/profile.example.yaml）")
    ap.add_argument("--mermaid", action="store_true", help="プロンプトの代わりに工程図（戻りも）を出す")
    ap.add_argument("--export", action="store_true", help="ダッシュ用の写しを作る")
    ap.add_argument("--check", action="store_true", help="--export と一緒に: 比べるだけ（ずれたら終了コード1）")
    args = ap.parse_args()
    try:
        if args.export:
            return 0 if export_dashboard(check=args.check) else 1
        if not args.agent:
            ap.error("--agent か --export を指定してください")
        reg = load_registry()
        aid = str(args.agent)
        flow = load_flow(aid, reg)
        if flow is None:
            print(f"{aid}: flow.json がありません（先に会話で起こすか、FlowForge から移す）", file=sys.stderr)
            return 2
        if args.mermaid:
            sys.stdout.write(build_mermaid(flow, with_returns=True, agent=(reg.get("agents") or {}).get(aid)))
            return 0
        mode = build_mode(aid, reg)
        vals = None if args.mode == "share" else flatten_profile(load_profile(args.profile))
        if args.lane and args.lane not in {l["id"] for l in flow["lanes"]}:
            print(f"レーン {args.lane} はありません（{', '.join(l['id'] for l in flow['lanes'])}）", file=sys.stderr)
            return 2
        sys.stdout.write(build_prompt(flow, (reg.get("agents") or {}).get(aid) or {}, mode=mode, profile=vals, lane_id=args.lane))
        return 0
    except FlowError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
