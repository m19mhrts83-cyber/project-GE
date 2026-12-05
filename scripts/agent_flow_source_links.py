#!/usr/bin/env python3
"""社員フォルダの入口に「フローの正」を書きそろえる（社員ビルダーへの転換・2026-12-06）。

フローの正（本線）= Jarvis ダッシュボード（/agent-team/<社員番号>）と、社員フォルダの flow.json。
FlowForge は「移行期間の参考（読むだけ）」として残す。

直す所（入口の文言とリンクだけ。社員の手順は変えない）:
- flow.md   … 1行目の見出しのすぐ下に自動ブロックを置く
- CLAUDE.md・README.md … 「## AIオートメーション（作業フロー）」の節の頭に自動ブロックを置く
  （節が無ければ最初の「## 」の前に節を足す）。節の中の「FlowForge（開く）」「FlowForge …（本線）」の
  見出し語を「移行期間の参考・読むだけ」に直す。
- flow.json が無い社員は「flow.json はまだ（flow.md の図が今の正）」と書く。

自動ブロックは <!-- flow-source:begin --> 〜 <!-- flow-source:end --> の間。手で直さない（このスクリプトを流す）。
何度流しても同じ結果。変化が無ければ何も書かない。AI は呼ばない。
ダッシュボードの URL の頭は profile の dashboard.base_url（直書きしない。空なら道筋 /agent-team/<番号> だけ書く）。
新しい社員は scripts/agent_scaffold.py が同じ形で作る（render_flow_block を共用）。

使い方:
  python scripts/agent_flow_source_links.py            # 何が変わるかを見るだけ
  python scripts/agent_flow_source_links.py --write    # 書く
  python scripts/agent_flow_source_links.py --check    # ずれていれば終了コード1
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_profile  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
HUB = REPO / "docs" / "AIエージェントチーム"
REG = HUB / "agents_registry.yaml"

BEGIN = "<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->"
END = "<!-- flow-source:end -->"
BLOCK_RE = re.compile(r"<!-- flow-source:begin[^\n]*-->\n.*?<!-- flow-source:end -->\n?", re.S)
SECTION = "## AIオートメーション（作業フロー）"
# 既にある「作業フロー」の節（この見出しがあれば新しい節は足さず、その頭に置く）
SECTION_RE = re.compile(r"^## (?:AIオートメーション（作業フロー）|作業フロー（FlowForge）)[^\n]*\n", re.M)
REF_LABEL = "移行期間の参考・読むだけ"
# 節の中の FlowForge の見出し語（本線・開く）を参考へ。デモ版などほかの語は残す
LABEL_RE = re.compile(r"^(\s*[-*]\s*\*\*FlowForge[^*（]*)（(?:開く|本線)）\*\*", re.M)


def dashboard_base(profile: dict[str, Any] | None = None) -> str:
    prof = profile if profile is not None else agent_profile.load()
    return str(agent_profile.get(prof, "dashboard.base_url") or "").rstrip("/")


def dashboard_ref(agent_id: str, base: str) -> str:
    path = f"/agent-team/{agent_id}"
    if base:
        return f"[Jarvis ダッシュボード {path}]({base}{path})"
    # profile に URL の頭が無い時は道筋だけ（推測で URL を作らない）
    return f"Jarvis ダッシュボード `{path}`"


def render_flow_block(
    agent_id: str, *, has_flow_json: bool, flowforge_url: str = "", base: str = "", kind: str = "flow"
) -> str:
    """自動ブロック。kind=flow は flow.md 用、entry は CLAUDE.md・README.md 用。"""
    dash = dashboard_ref(agent_id, base)
    if has_flow_json:
        main = f"- **フローの正**: {dash}と、このフォルダの [`flow.json`](./flow.json)"
    elif kind == "flow":
        main = f"- **フローの正**: {dash}。flow.json はまだ（この flow.md の図が今の正）"
    else:
        main = f"- **フローの正**: {dash}。flow.json はまだ（[`flow.md`](./flow.md) の図が今の正）"
    if kind == "entry" and has_flow_json:
        main += "（図は [`flow.md`](./flow.md)）"
    lines = [BEGIN, main]
    if flowforge_url:
        fid = flowforge_url.rstrip("/").rsplit("/", 1)[-1]
        lines.append(f"- FlowForge は{REF_LABEL}: [{fid}]({flowforge_url})")
    lines.append("- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）")
    lines.append(END)
    return "\n".join(lines) + "\n"


def _replace_or_none(text: str, block: str) -> str | None:
    if BLOCK_RE.search(text):
        return BLOCK_RE.sub(lambda _m: block, text, count=1)
    return None


def apply_flow_md(text: str, block: str) -> str:
    """flow.md: 1行目の見出しの直後（空行1つを挟む）に置く。"""
    out = _replace_or_none(text, block)
    if out is not None:
        return out
    lines = text.splitlines(keepends=True)
    if lines and lines[0].startswith("# "):
        head, rest = lines[0], "".join(lines[1:]).lstrip("\n")
        if not head.endswith("\n"):
            head += "\n"
        return f"{head}\n{block}\n{rest}"
    return f"{block}\n{text}"


def _section_span(text: str) -> tuple[int, int] | None:
    """「## AIオートメーション（作業フロー）」等の節（見出し行の次〜次の ## の前）。"""
    m = SECTION_RE.search(text)
    if not m:
        return None
    nxt = re.search(r"^#{1,2} ", text[m.end():], re.M)
    end = m.end() + nxt.start() if nxt else len(text)
    return m.end(), end


def apply_entry_md(text: str, block: str) -> str:
    """CLAUDE.md・README.md: 節の頭に自動ブロック、節の中の FlowForge 見出し語を参考へ。"""
    out = _replace_or_none(text, block)
    if out is None:
        span = _section_span(text)
        if span:
            start, _end = span
            body = text[start:].lstrip("\n")
            out = f"{text[:start]}\n{block}\n{body}"
        else:
            m = re.search(r"^## ", text, re.M)
            sec = f"{SECTION}\n\n{block}\n"
            if m:
                out = f"{text[:m.start()]}{sec}{text[m.start():]}"
            else:
                out = text.rstrip("\n") + f"\n\n{sec}"
    span = _section_span(out)
    if span:
        start, end = span
        out = out[:start] + LABEL_RE.sub(lambda m: f"{m.group(1)}（{REF_LABEL}）**", out[start:end]) + out[end:]
    return out


def plan(registry: dict[str, Any], hub: Path = HUB, base: str | None = None) -> dict[Path, str]:
    """直す必要のあるファイル → 新しい中身。"""
    base = dashboard_base() if base is None else base
    changes: dict[Path, str] = {}
    for aid, a in sorted((registry.get("agents") or {}).items(), key=lambda x: str(x[0])):
        folder = hub / str(a.get("path") or "")
        if not a.get("path") or not folder.is_dir():
            continue
        has_json = (folder / "flow.json").is_file()
        ff = str(a.get("flowforge_url") or "")
        for name, kind, fn in (
            ("flow.md", "flow", apply_flow_md),
            ("CLAUDE.md", "entry", apply_entry_md),
            ("README.md", "entry", apply_entry_md),
        ):
            p = folder / name
            if not p.is_file():
                continue
            old = p.read_text(encoding="utf-8")
            block = render_flow_block(str(aid), has_flow_json=has_json, flowforge_url=ff, base=base, kind=kind)
            new = fn(old, block)
            if new != old:
                changes[p] = new
    return changes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--write", action="store_true", help="書く（既定は見るだけ）")
    g.add_argument("--check", action="store_true", help="ずれていれば終了コード1")
    args = ap.parse_args()
    registry = yaml.safe_load(REG.read_text(encoding="utf-8")) or {}
    changes = plan(registry)
    for p in sorted(changes):
        print(f"  {'書いた' if args.write else 'ずれ'}: {p.relative_to(REPO)}")
        if args.write:
            p.write_text(changes[p], encoding="utf-8")
    folders = len({p.parent for p in changes})
    print(f"flow-source: {len(changes)} ファイル／{folders} フォルダ{'を直した' if args.write else 'が対象'}")
    return 1 if (args.check and changes) else 0


if __name__ == "__main__":
    raise SystemExit(main())
