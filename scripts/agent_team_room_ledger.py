#!/usr/bin/env python3
"""室ごとの台帳（社員の仕様・設計を変えた履歴）を、今ある記録からプログラムで作る（2026-12-06 松野さん決定）。

手で書かない。AI は呼ばない。隊長（隊長がいない室は大佐）は、設計を変えた時に flow.json の review_log へ1行書くだけ。

  元にする記録                                                 台帳に出る物
  docs/AIエージェントチーム/<室>/<社員>/flow.json の review_log   見直しの行（何を・誰の決定で・なぜ・PR）
  apps/jarvis-dashboard/data/agentTeamChanges.json              段階の変化（新しく作った・格上げ・止めた…。registry の Git の履歴から週ごと）
  git log（flow.json に review_log の行が入ったコミット）          PR の番号（review_log に pr が無い時だけ）
  agentOrg.json・agentTeam.json                                  室の名前・見る人（隊長／大佐）・止めている室

書く物（中身が変わる時だけ。日付や時刻を入れないので、同じ記録なら同じ結果）:
  docs/AIエージェントチーム/<室>/00_台帳.md          室ごとの台帳（自動生成・手で直さない旨の囲みつき）
  apps/jarvis-dashboard/data/agentRoomLedger.json    ダッシュボード /agent-team の室の台帳

review_log の1行の形（config/agent_flow.schema.json）:
  date（日付）・change（何を）・decided_by（誰の決定で）・why（なぜ）は必ず。by（書いた人）・source_url・pr は任意。
  欠けている行は「点検」として数え、台帳とダッシュボードに出す（Slack は増やさない）。止めている室は対象外。
公開リポなので、メール・電話・口座・IP・金額らしき物が混ざった行は台帳に出さず、件数と場所だけ出す（標準出力にも出す）。

  python scripts/agent_team_room_ledger.py            # 変わる時だけ書く
  python scripts/agent_team_room_ledger.py --check    # 書かずに、変わるかだけ（変わるなら終了コード 1）
動かす所: GitHub Actions agent-team-sync の週次（土曜 07:30 JST。agent_team_weekly_changes.py の後）と、手元。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from public_repo_guard import load_allow, scan_line  # noqa: E402

HUB_REL = "docs/AIエージェントチーム"
HUB = ROOT / HUB_REL
REGISTRY = HUB / "agents_registry.yaml"
DATA = ROOT / "apps" / "jarvis-dashboard" / "data"
CHANGES = DATA / "agentTeamChanges.json"
ORG = DATA / "agentOrg.json"
TEAM = DATA / "agentTeam.json"
OUT_JSON = DATA / "agentRoomLedger.json"
LEDGER_NAME = "00_台帳.md"

ROOM_DIR = re.compile(r"^(\d00)_(.+)$")
MEMBER_DIR = re.compile(r"^(\d{3})_(.+)$")
PR_IN_SUBJECT = re.compile(r"\(#(\d+)\)\s*$")
PR_REF = re.compile(r"(?:pull/|#)(\d+)\s*$")
# 金額らしき物（公開リポに出さない）。「万円」「円」「¥」の前の数字
MONEY_RE = re.compile(r"(?:[¥￥]\s?\d[\d,]*|\d[\d,.]*\s?(?:億|万|千)?円)")

REQUIRED = [("change", "何を"), ("decided_by", "誰の決定で"), ("why", "なぜ")]
STAGE_WORD = {"created": "新しく作った", "up": "格上げ", "down": "格下げ", "stopped": "止めた", "resumed": "再開", "removed": "登録から外した"}
STAGE_SOURCE = "registry の記録（agent-team-sync の週次・Git の履歴）"

BEGIN = "<!-- 自動生成ここから: scripts/agent_team_room_ledger.py。手で直さない（直すのは各社員の flow.json の review_log） -->"
END = "<!-- 自動生成ここまで -->"


def _t(v: Any) -> str:
    return str(v or "").strip()


def _git(*args: str) -> str:
    r = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=ROOT, capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


# ---------------------------------------------------------------- 読む
def scan_flows(hub: Path = HUB) -> list[dict[str, Any]]:
    """社員の flow.json を読む。[{room, member, member_name, path, review_log}]"""
    out: list[dict[str, Any]] = []
    if not hub.is_dir():
        return out
    for d in sorted(hub.iterdir()):
        rm = ROOM_DIR.match(d.name)
        if not rm or not d.is_dir():
            continue
        for s in sorted(d.iterdir()):
            sm = MEMBER_DIR.match(s.name)
            f = s / "flow.json"
            if not sm or not f.is_file() or sm.group(1).endswith("00"):
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                # 読めない flow.json を「履歴なし」として扱わない。点検に出す
                out.append({"room": rm.group(1), "member": sm.group(1), "member_name": sm.group(2), "path": f.relative_to(hub.parent.parent).as_posix(), "review_log": None})
                continue
            log = data.get("review_log") if isinstance(data, dict) else None
            out.append(
                {
                    "room": rm.group(1),
                    "member": sm.group(1),
                    "member_name": sm.group(2),
                    "path": f.relative_to(hub.parent.parent).as_posix(),
                    "review_log": [r for r in (log or []) if isinstance(r, dict)],
                }
            )
    return out


def pr_from_git(path: str, change: str) -> str:
    """review_log の行が flow.json に入ったコミットの PR 番号（squash の題の末尾 (#N)）。分からなければ空。"""
    if not change:
        return ""
    log = _git("log", "--format=%s", "-S", change, "--", path)
    subjects = [s for s in log.splitlines() if s.strip()]
    # 新しい順に並ぶので、いちばん古い（行を入れた）方から PR 番号を探す
    for s in reversed(subjects):
        m = PR_IN_SUBJECT.search(s)
        if m:
            return m.group(1)
    return ""


def pr_number(raw: Any) -> str:
    t = _t(raw)
    if not t:
        return ""
    if t.isdigit():
        return t
    m = PR_REF.search(t)
    return m.group(1) if m else ""


def repo_url() -> str:
    env = os.environ.get("GITHUB_REPOSITORY")
    if env:
        return f"https://github.com/{env}"
    url = _git("remote", "get-url", "origin").strip()
    m = re.search(r"github\.com[:/](.+?)(?:\.git)?$", url)
    return f"https://github.com/{m.group(1)}" if m else ""


def registry_rooms(path: Path = REGISTRY) -> dict[str, str]:
    """{社員番号: 室の番号}（registry の path から）。段階の変化の行を室へ振り分けるのに使う。"""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    out: dict[str, str] = {}
    for aid, row in (data.get("agents") or {}).items():
        if isinstance(row, dict):
            m = re.match(r"^(\d00)_", _t(row.get("path")))
            if m:
                out[str(aid)] = m.group(1)
    return out


def _load_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except json.JSONDecodeError:
        raise SystemExit(f"{p.relative_to(ROOT)} が読めません（JSON の形が壊れています）。台帳は書き換えません。")


# ---------------------------------------------------------------- 組み立て
def is_sensitive(texts: list[str], allow: set[str]) -> bool:
    for t in texts:
        if not t:
            continue
        if scan_line(t, allow) or MONEY_RE.search(t):
            return True
    return False


def review_rows(flows: list[dict[str, Any]], allow: set[str], pr_lookup=pr_from_git) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """見直しの行・欠けている行・出さなかった行・読めない flow.json。"""
    rows: list[dict] = []
    missing: list[dict] = []
    hidden: list[dict] = []
    unreadable: list[dict] = []
    for f in flows:
        if f["review_log"] is None:
            unreadable.append({"room": f["room"], "member": f["member"], "member_name": f["member_name"], "path": f["path"]})
            continue
        for k, r in enumerate(f["review_log"]):
            row = {
                "room": f["room"],
                "member": f["member"],
                "member_name": f["member_name"],
                "kind": "review",
                "date": _t(r.get("date")),
                "change": _t(r.get("change")),
                "decided_by": _t(r.get("decided_by")),
                "why": _t(r.get("why")),
                "by": _t(r.get("by")),
                "pr": pr_number(r.get("pr")) or pr_lookup(f["path"], _t(r.get("change"))),
                "order": k,
            }
            if is_sensitive([row["change"], row["decided_by"], row["why"], row["by"]], allow):
                hidden.append({"room": f["room"], "member": f["member"], "member_name": f["member_name"], "date": row["date"]})
                continue
            lack = [w for key, w in REQUIRED if not row[key]] + ([] if row["date"] else ["日付"])
            row["missing"] = lack
            if lack:
                missing.append({"room": f["room"], "member": f["member"], "member_name": f["member_name"], "date": row["date"], "change": row["change"][:40], "lack": lack})
            rows.append(row)
    return rows, missing, hidden, unreadable


def stage_rows(changes: dict, member_room: dict[str, str], keep: list[dict]) -> list[dict]:
    """段階の変化（agentTeamChanges.json の週ごとの差）。前の台帳にある行は残す（12週より古くなっても消えない）。"""
    out: dict[tuple, dict] = {}
    for r in keep:
        if r.get("kind") == "stage":
            out[(r["member"], r["date"], r.get("stage", ""), r["change"])] = r
    for w in changes.get("weeks") or []:
        end = _t(w.get("week_end"))
        for c in w.get("changes") or []:
            aid = _t(c.get("id"))
            kind = _t(c.get("kind"))
            if not aid or kind not in STAGE_WORD:
                continue
            room = member_room.get(aid) or (aid[0] + "00" if aid[:1].isdigit() else "")
            frm, to = _t(c.get("from")), _t(c.get("to"))
            arrow = f"{frm}→{to}" if frm and to else (to or frm)
            change = f"段階: {STAGE_WORD[kind]}（{arrow}）"
            row = {
                "room": room,
                "member": aid,
                "member_name": _t(c.get("name")),
                "kind": "stage",
                "stage": kind,
                "date": end,
                "week_start": _t(w.get("week_start")),
                "change": change,
                "decided_by": "",
                "why": _t(c.get("reason")),
                "by": STAGE_SOURCE,
                "pr": "",
                "missing": [],
                "order": 0,
            }
            out[(aid, end, kind, change)] = row
    return list(out.values())


def sort_rows(rows: list[dict]) -> list[dict]:
    # 新しい順。同じ日なら見直しの行を先に、同じ社員の中では後から書いた行を先に
    return sorted(rows, key=lambda r: (r["date"], r["kind"] == "review", r["member"] if r["kind"] == "stage" else "", r["order"]), reverse=True)


def build(flows, changes, org, team, member_room, prev, allow, pr_lookup=pr_from_git, repo="") -> dict:
    reviews, missing, hidden, unreadable = review_rows(flows, allow, pr_lookup)
    # 前の台帳の行には室と並びの番号が無い（書き出しで外す）ので、ここで付け直す
    prev_rows = [{**r, "room": room.get("id"), "order": 0} for room in (prev.get("rooms") or []) for r in (room.get("rows") or [])]
    stages = stage_rows(changes, member_room, prev_rows)
    dept_status = {d.get("id"): d for d in (team.get("departments") or []) if isinstance(d, dict)}
    lead = org.get("lead") or {}
    rooms = []
    for r in org.get("rooms") or []:
        rid = r["id"]
        d = dept_status.get(rid) or {}
        stopped = _t(d.get("status")).startswith("停止")
        cap = r.get("captain")
        if stopped:
            watcher = f"対象外（止めている室{('・役目は ' + _t(d.get('moved_to')) + ' へ') if d.get('moved_to') else ''}）"
        elif cap:
            watcher = f"隊長 {cap.get('name')}"
        else:
            watcher = f"大佐 {lead.get('name') or ''}（隊長がいない室）".replace("大佐 大佐", "大佐")
        rows = sort_rows([x for x in reviews + stages if x["room"] == rid])
        miss = [] if stopped else [m for m in missing if m["room"] == rid]
        rooms.append(
            {
                "id": rid,
                "name": r.get("name") or "",
                "has_folder": bool(r.get("has_folder")),
                "stopped": stopped,
                "watcher": watcher,
                "rows": [{k: v for k, v in x.items() if k not in ("room", "order")} for x in rows],
                "counts": {
                    "rows": len(rows),
                    "review": sum(1 for x in rows if x["kind"] == "review"),
                    "stage": sum(1 for x in rows if x["kind"] == "stage"),
                    "missing": len(miss),
                },
                "missing": [{k: v for k, v in m.items() if k != "room"} for m in miss],
                "hidden": [{k: v for k, v in h.items() if k != "room"} for h in hidden if h["room"] == rid],
                "unreadable": [{k: v for k, v in u.items() if k != "room"} for u in unreadable if u["room"] == rid],
            }
        )
    return {
        "generated_by": "scripts/agent_team_room_ledger.py",
        "source_note": "各社員の flow.json の review_log と、registry の段階の変化（agentTeamChanges.json）から作成。手で書かない。PR は review_log の pr か、行が入ったコミットの題から",
        "row_rule": "review_log の1行 = date（日付）・change（何を）・decided_by（誰の決定で）・why（なぜ）。by（書いた人）・pr・source_url は任意",
        "repo_url": repo,
        "rooms": rooms,
        "counts": {
            "rows": sum(r["counts"]["rows"] for r in rooms),
            "review": sum(r["counts"]["review"] for r in rooms),
            "stage": sum(r["counts"]["stage"] for r in rooms),
            "missing": sum(r["counts"]["missing"] for r in rooms),
            "hidden": sum(len(r["hidden"]) for r in rooms),
            "unreadable": sum(len(r["unreadable"]) for r in rooms),
        },
    }


# ---------------------------------------------------------------- 書き出し
def _cell(s: str) -> str:
    return (s or "—").replace("|", "／").replace("\n", " ")


def render_md(room: dict, repo: str) -> str:
    L: list[str] = []
    w = L.append
    w(f"# {room['id']} {room['name']} — 台帳（仕様・設計の変更の履歴）")
    w("")
    w(BEGIN)
    w("")
    w("> **自動生成・手で直さない。** 毎週土曜 07:30（GitHub Actions agent-team-sync）に作り直します。")
    w("> 設計を変えた時は、その社員の `flow.json` の `review_log` に1行（日付・何を・誰の決定で・なぜ）を足すだけ。台帳は自動。")
    w(f"> 見る人: {room['watcher']}")
    w("")
    c = room["counts"]
    w(f"- 行数: {c['rows']}（見直し {c['review']}・段階の変化 {c['stage']}）")
    if room["stopped"]:
        w("- 点検: 対象外（止めている室）")
    else:
        w(f"- 点検（review_log の欠け）: {c['missing']} 行")
    w("")
    if room["missing"]:
        w("## 欠けている行（足すのは隊長／隊長がいない室は大佐）")
        w("")
        for m in room["missing"]:
            w(f"- {m['member']} {m['member_name']}・{m['date'] or '日付なし'}「{m['change'] or '—'}」: {'・'.join(m['lack'])} が無い")
        w("")
    if room["hidden"]:
        w("## 台帳に出さなかった行（公開リポに出せない語が混ざっている。flow.json の行を直す）")
        w("")
        for h in room["hidden"]:
            w(f"- {h['member']} {h['member_name']}・{h['date'] or '日付なし'}")
        w("")
    if room["unreadable"]:
        w("## 読めない flow.json（履歴が無いのではなく、読めていない）")
        w("")
        for u in room["unreadable"]:
            w(f"- {u['member']} {u['member_name']}: `{u['path']}`")
        w("")
    w("## 履歴（新しい順）")
    w("")
    if not room["rows"]:
        w("まだ行はありません。")
    else:
        w("| 日付 | 社員 | 何を変えたか | 誰の決定 | なぜ | PR |")
        w("|---|---|---|---|---|---|")
        for r in room["rows"]:
            date = f"〜{r['date']}（週）" if r["kind"] == "stage" else r["date"]
            who = r["decided_by"] or ("（記録なし）" if r["kind"] == "stage" else "**未記入**")
            why = r["why"] or ("—" if r["kind"] == "stage" else "**未記入**")
            pr = f"[#{r['pr']}]({repo}/pull/{r['pr']})" if r["pr"] and repo else (f"#{r['pr']}" if r["pr"] else "—")
            w(f"| {date} | {r['member']} {_cell(r['member_name'])} | {_cell(r['change'])} | {_cell(who)} | {_cell(why)} | {pr} |")
    w("")
    w(END)
    return "\n".join(L) + "\n"


def render_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def room_dir(rid: str, hub: Path = HUB) -> Path | None:
    for d in hub.iterdir() if hub.is_dir() else []:
        m = ROOM_DIR.match(d.name)
        if m and m.group(1) == rid and d.is_dir():
            return d
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="書かずに、変わるかだけ確かめる（変わるなら終了コード 1）")
    args = ap.parse_args()

    flows = scan_flows()
    if not flows:
        print("社員の flow.json が1つも読めません。台帳は書き換えません。", file=sys.stderr)
        return 2
    org = _load_json(ORG)
    if not org.get("rooms"):
        print("agentOrg.json に室がありません（先に scripts/agent_team_org_chart.py）。台帳は書き換えません。", file=sys.stderr)
        return 2
    prev = _load_json(OUT_JSON)
    repo = repo_url() or _t(prev.get("repo_url"))
    data = build(flows, _load_json(CHANGES), org, _load_json(TEAM), registry_rooms(), prev, load_allow(), repo=repo)

    writes: list[tuple[Path, str]] = []
    if render_json(data) != (OUT_JSON.read_text(encoding="utf-8") if OUT_JSON.is_file() else ""):
        writes.append((OUT_JSON, render_json(data)))
    for room in data["rooms"]:
        d = room_dir(room["id"])
        if not d:
            continue
        p = d / LEDGER_NAME
        text = render_md(room, repo)
        if not p.is_file() or p.read_text(encoding="utf-8") != text:
            writes.append((p, text))

    c = data["counts"]
    summary = f"室の台帳: {c['rows']} 行（見直し {c['review']}・段階 {c['stage']}）・欠けている行 {c['missing']}・出さなかった行 {c['hidden']}"
    per_room = "・".join(f"{r['id']} {r['counts']['rows']}行/欠け{r['counts']['missing']}" for r in data["rooms"])
    for r in data["rooms"]:
        for h in r["hidden"]:
            print(f"出さなかった行（公開リポに出せない語）: {h['member']} {h['member_name']} {h['date']}")
        for u in r["unreadable"]:
            print(f"読めない flow.json: {u['path']}", file=sys.stderr)
    if not writes:
        print(f"変化なし（{summary}）")
        return 0
    if args.check:
        print(f"台帳が変わります: {', '.join(p.relative_to(ROOT).as_posix() for p, _ in writes)}")
        return 1
    for p, text in writes:
        p.write_text(text, encoding="utf-8")
    print(summary)
    print(per_room)
    gh_sum = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh_sum:
        with open(gh_sum, "a", encoding="utf-8") as f:
            f.write(f"- {summary}\n- {per_room}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
