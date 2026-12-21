#!/usr/bin/env python3
"""余り枠シリーズ③: まだ動いていない社員の具体化の待ち行列（AI を呼ばない）。

  refresh    社員登記（apps/jarvis-dashboard/data/agentTeam.json）から「まだ動いていない社員」を
             優先順に並べ、~/.jarvis_state/spare_window/employee_queue.json に書く（リポの外）。
  next       次の1体（先頭の1件だけ）を返す。同時に進めるのは MAX_ACTIVE 体まで（既定3・--max-active で変更）。
             空きがあれば優先順で最初の pending（新しく始める1体）、空きが無ければ進行中の先頭。
  active     進行中（drafted|trial|bugfix）の全員と空きの数を返す。
  mark       --id 社員 --stage drafted|trial|bugfix|operational|skipped --note '...'
  precheck   余り枠の窓（claude）が開いていて、進められる物がある時だけ exit 0。
  list       待ち行列を表示。

安全: 新しい社員は必ず試運転（dry-run・送信なし・削除なし・お金なし）で始める。
本番の送信・お金・削除は松野さんの了承まで入れない。既存の社員・定時は止めない・消さない。
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spare_window  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
TEAM_JSON = "apps/jarvis-dashboard/data/agentTeam.json"
DOCS = "docs/AIエージェントチーム"
STAGES = ("drafted", "trial", "bugfix", "operational", "skipped")
IN_PROGRESS = ("drafted", "trial", "bugfix")  # 着手済み・まだ終わっていない
DONE = ("operational", "skipped")
MAX_ACTIVE = 3  # 同時に進める上限（2026-12-21 松野さんの方針で 1→3。--max-active で変えられる）
TODO_STATUS = ("候補", "設計中", "製作中")     # 登記簿の段階（運用・運用確認・停止は対象外）
STATUS_RANK = {"製作中": 0, "設計中": 1, "候補": 2}
RUNNING = {"運用": 0, "運用確認": 1}
MONEY_WORDS = re.compile(r"送金|振込|資金移動|寄せ|課金|年会費|決済|支払")
SEND_WORDS = re.compile(r"送信|送付|返信|投稿|削除|通知")
# 「送信はしない」「送信は人」のように否定・人手と書かれた所は触らない側に数える
NEGATED = re.compile(r"(送信|送金|削除|課金|投稿|通知)(は|を|も)?(人|しない|なし|禁止|不可|行わない|しません|せず)")


def queue_path():
    return spare_window.state_dir() / "employee_queue.json"


def now_iso(now=None):
    return (now or datetime.now(timezone.utc)).isoformat()


def risk_of(agent, flow):
    """(段階, 理由)。0=送信もお金も触らない 1=送信・削除など外へ出る 2=お金。"""
    perm = agent.get("permissions") if isinstance(agent.get("permissions"), dict) else {}
    text = " ".join(str(x) for x in (agent.get("name"), agent.get("summary"), perm.get("can_do"),
                                     (flow or {}).get("purpose")) if x)
    text = NEGATED.sub("", text)
    money = MONEY_WORDS.findall(text)
    if money:
        return 2, "お金に触れる語: " + "・".join(sorted(set(money)))
    send = SEND_WORDS.findall(text)
    if send:
        return 1, "外へ出る語: " + "・".join(sorted(set(send)))
    return 0, "送信・お金・削除に触れない"


def flow_solidity(path):
    """(0〜3, flow, 理由)。流れ図があり・本人確認済み・未確認の項目なし、を1点ずつ。"""
    try:
        flow = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0, None, "流れ図なし"
    score, notes = 0, []
    if len(flow.get("nodes") or []) >= 4:
        score += 1
        notes.append("工程{}".format(len(flow["nodes"])))
    if flow.get("confirmed_by"):
        score += 1
        notes.append("本人確認済み")
    if not flow.get("unconfirmed"):
        score += 1
        notes.append("未確認なし")
    return score, flow, "・".join(notes) or "流れ図は骨だけ"


def pick_peers(agent, agents, limit=2):
    """型にする近い既存の社員（動いている・流れ図あり）を1〜2体。"""
    scored = []
    for other in agents:
        if other["id"] == agent["id"] or other.get("status") not in RUNNING:
            continue
        score, why = 0, []
        if other.get("department_id") == agent.get("department_id"):
            score += 4
            why.append("同じ室")
        for key, label in (("trigger", "同じ開始の型"), ("report", "同じ報告の型"), ("tool_assigned", "同じ道具")):
            if agent.get(key) and agent.get(key) == other.get(key):
                score += 2 if key == "trigger" else 1
                why.append(label)
        if score < 2:
            continue
        scored.append((-score, RUNNING[other["status"]], abs(int(other["id"]) - int(agent["id"])), other["id"], other, why))
    scored.sort(key=lambda row: row[:4])
    return [{"id": row[4]["id"], "name": row[4]["name"], "status": row[4]["status"],
             "why": "・".join(row[5]) + "（" + row[4]["status"] + "）"} for row in scored[:limit]]


def build_items(team, repo=REPO):
    agents = team["agents"]
    captains = {d["id"]: d.get("lead", {}) for d in team["departments"]}
    items = []
    for agent in agents:
        status = agent.get("status")
        no_schedule = not (agent.get("schedule") or "").strip()
        if status not in TODO_STATUS and not (status == "運用確認" and no_schedule):
            continue
        score, flow, flow_note = flow_solidity(Path(repo) / DOCS / agent["path"] / "flow.json")
        risk, risk_note = risk_of(agent, flow)
        lead = captains.get(agent.get("department_id"), {})
        has_captain = lead.get("kind") == "orca_bot"
        items.append({
            "id": agent["id"], "name": agent["name"], "room": agent.get("department_name"),
            "registry_status": status, "has_schedule": not no_schedule, "risk": risk, "risk_note": risk_note,
            "flow_score": score, "flow_note": flow_note, "has_captain": has_captain,
            "model_peers": pick_peers(agent, agents),
            "_key": (risk, -score, 0 if has_captain else 1, STATUS_RANK.get(status, 3), agent["id"]),
        })
    items.sort(key=lambda item: item["_key"])
    for rank, item in enumerate(items, 1):
        del item["_key"]
        item["rank"] = rank
        item["reason"] = "{}／流れ図: {}／{}".format(
            item["risk_note"], item["flow_note"], "室の隊長あり" if item["has_captain"] else "室の隊長なし")
    return items


def refresh(now=None, repo=REPO, path=None):
    path = Path(path) if path else queue_path()
    team = json.loads((Path(repo) / TEAM_JSON).read_text(encoding="utf-8"))
    old = spare_window.read_json(path, {})
    old_items = {i["id"]: i for i in old.get("items", []) if isinstance(i, dict) and "id" in i}
    fresh = build_items(team, repo)
    fresh_ids = {i["id"] for i in fresh}
    for item in fresh:
        prev = old_items.get(item["id"], {})
        item["stage"] = prev.get("stage", "pending")
        item["note"] = prev.get("note", "")
        item["history"] = prev.get("history", [])
    # 登記が動いた（運用になった等）が途中の物は残す。終わった物は履歴として残す
    for pid, prev in old_items.items():
        if pid not in fresh_ids and (prev.get("stage") in IN_PROGRESS or prev.get("stage") in DONE):
            fresh.append(dict(prev, rank=len(fresh) + 1))
    queue = {"updated_at": now_iso(now), "source": TEAM_JSON, "items": fresh}
    spare_window.write_json(path, queue)
    return queue


def load_queue(path=None):
    queue = spare_window.read_json(Path(path) if path else queue_path(), None)
    return queue if isinstance(queue, dict) and isinstance(queue.get("items"), list) else None


def active_items(queue):
    """進行中（drafted|trial|bugfix）の全員。優先順のまま。"""
    return [i for i in queue["items"] if i.get("stage") in IN_PROGRESS]


def next_item(queue, max_active=MAX_ACTIVE):
    """先頭の1件だけを返す。空きがあれば優先順で最初の pending（新しく始める1体）、
    空きが無い・pending が無ければ進行中の先頭。何も無ければ None。"""
    active = active_items(queue)
    if len(active) < max_active:
        for item in queue["items"]:
            if item.get("stage", "pending") == "pending":
                return item
    return active[0] if active else None


def mark(queue, emp_id, stage, note, now=None, max_active=MAX_ACTIVE):
    if stage not in STAGES:
        raise ValueError("stage must be one of " + "|".join(STAGES))
    target = next((i for i in queue["items"] if i["id"] == emp_id), None)
    if target is None:
        raise ValueError("unknown id " + emp_id)
    others = [i for i in active_items(queue) if i["id"] != emp_id]
    if stage in IN_PROGRESS and target.get("stage") not in IN_PROGRESS and len(others) >= max_active:
        raise ValueError("進行中が上限（同時に{}体）: {}".format(max_active, ",".join(i["id"] for i in others)))
    target["stage"], target["note"] = stage, note
    target.setdefault("history", []).append({"at": now_iso(now), "stage": stage, "note": note})
    queue["updated_at"] = now_iso(now)
    return target


def precheck(now=None, window=None, path=None, max_active=MAX_ACTIVE):
    """窓（claude）が開いていて、待ち行列に進める物がある時だけ open。"""
    window = window if window is not None else spare_window.status("claude", now=now)
    result = {"open": False, "window": window}
    if not window.get("open"):
        result["reason"] = "window_closed: " + str(window.get("reason"))
        return result
    queue = load_queue(path)
    if queue is None:
        queue = refresh(now=now, path=path)
    item = next_item(queue, max_active)
    if item is None:
        result["reason"] = "queue_empty"
        return result
    result.update(open=True, reason="window_open_and_queue_has_work", next=item)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--max-active", type=int, default=MAX_ACTIVE,
                        help="同時に進める上限（既定 {}）".format(MAX_ACTIVE))
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("refresh", "next", "precheck", "list", "active"):
        sub.add_parser(name)
    p = sub.add_parser("mark")
    p.add_argument("--id", required=True)
    p.add_argument("--stage", required=True, choices=STAGES)
    p.add_argument("--note", default="")
    args = parser.parse_args(argv)

    if args.command == "refresh":
        queue = refresh()
        todo = [i for i in queue["items"] if i.get("stage", "pending") == "pending"]
        print(json.dumps({"updated_at": queue["updated_at"], "total": len(queue["items"]), "pending": len(todo),
                          "top": [dict({k: i[k] for k in ("rank", "id", "name", "reason")},
                                       peers=[p["id"] + p["name"] for p in i["model_peers"]])
                                  for i in todo[:5]]}, ensure_ascii=False, indent=2))
        return 0
    if args.command == "precheck":
        result = precheck(max_active=args.max_active)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["open"] else 1
    queue = load_queue()
    if queue is None:
        queue = refresh()
    if args.command == "active":
        active = active_items(queue)
        print(json.dumps({"max_active": args.max_active, "slots_left": max(0, args.max_active - len(active)),
                          "active": [{k: i.get(k) for k in ("rank", "id", "name", "stage", "note")} for i in active]},
                         ensure_ascii=False, indent=2))
        return 0
    if args.command == "next":
        item = next_item(queue, args.max_active)
        print(json.dumps(item, ensure_ascii=False, indent=2))
        return 0 if item else 1
    if args.command == "list":
        for i in queue["items"]:
            print("{:>2} {} {} [{}] {}".format(i["rank"], i["id"], i["name"], i.get("stage", "pending"), i.get("reason", "")))
        return 0
    try:
        item = mark(queue, args.id, args.stage, args.note, max_active=args.max_active)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    spare_window.write_json(queue_path(), queue)
    print(json.dumps({"id": item["id"], "stage": item["stage"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
