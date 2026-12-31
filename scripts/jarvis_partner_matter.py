#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""パートナーの用件（アイテム826）: 台帳の今ある欄に状態・待ち・期限・リンクを書く道具と、毎朝の見張りの中身。

置き場（新しい表・列・許可値は無い）:
  comm_items.work_status（drafted=対応中・waiting=相手待ち・done=完了）／due_on（期限）／
  payload.matter（見出し・待ちの種類・次の一手・担当・Orca の番号・確かめた根拠・フォローの結果）／
  comm_links target_type=todoist_task
判定は画面（apps/jarvis-dashboard/lib/partnerMatters.ts）と同じ。例は tests/fixtures/partnerMatters.json で両方を試す。

毎朝の見張りは scripts/jarvis_record_health_watch.py（7:10）が watch() を呼ぶ。新しい定時は無い。
  知らせる物: 期限切れ・待ちが長い・本人の判断待ち だけ。ふだんは integrity_checks（check_group=partners）に黙って残す
  重なり止め: 鍵 = 社（フォルダ番号）＋用件（行の id）＋理由＋期限。同じ鍵は1回だけ。担当のフォローが
              remindAfterDays 日残らなければ、あと1回だけ知らせる（合わせて2回まで）
  この道具は Todoist を作らない・開き直さない・閉じない。外へ送らない（Todoist は状態を読むだけ）

使い方（書く命令は --apply が無ければ見るだけ。書く前の値は ~/.jarvis_state/826/ に控える）:
  python3 scripts/jarvis_partner_matter.py list
  python3 scripts/jarvis_partner_matter.py set <行id> --label 見出し --status waiting --wait them --due 2026-01-15 \\
      --owner 担当 --next 次の一手 --orca <ボットid>:<番号> --todoist <タスクid> [--party <party_id>] [--apply]
  python3 scripts/jarvis_partner_matter.py followup <行id> --by 担当 --result 結果 [--next ..] [--due ..] [--wait ..] [--apply]
  python3 scripts/jarvis_partner_matter.py confirm <行id> --by 担当 --basis 確かめた根拠 [--apply]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_owner_decision_log import _load_env_file, supabase_client  # noqa: E402

JST = timezone(timedelta(hours=9))
POLICY = json.loads((Path(__file__).resolve().parents[1] / "apps/jarvis-dashboard/data/partnerMatterPolicy.json")
                    .read_text(encoding="utf-8"))
GROUP = "partners"
COLS = "id,party_id,category,occurred_at,work_status,due_on,payload"
WAIT = {"docs": "資料待ち", "them": "相手待ち", "owner": "本人の判断待ち"}
REASON = {"overdue": "期限切れ", "long": "待ちが長い", "owner": "本人の判断待ち"}
DEFAULT_OWNER = "★000特命_シャア大佐"
STATE_DIR = Path.home() / ".jarvis_state/826"


def _day(v: Any) -> str | None:
    return v if isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else None


def matter_of(row: dict) -> dict:
    return (row.get("payload") or {}).get("matter") or {}


def evaluate(row: dict, today: date) -> dict[str, Any]:
    """1件の用件の今。lib/partnerMatters.ts の evaluateMatter と同じ。"""
    m = matter_of(row)
    c = m.get("confirmed") or {}
    confirmed = bool(_day(c.get("at")) and str(c.get("basis") or "").strip())
    ws = row.get("work_status")
    closed = ws in ("done", "no_action")
    state = ("done" if confirmed else "unconfirmed") if closed else {"waiting": "waiting", "drafted": "doing"}.get(ws, "todo")
    wait = None if closed else (m.get("wait") if m.get("wait") in WAIT else ("them" if state == "waiting" else None))
    since = _day(m.get("since")) or datetime.fromisoformat(
        str(row["occurred_at"]).replace("Z", "+00:00")).astimezone(JST).date().isoformat()
    days = max(0, (today - date.fromisoformat(since)).days)
    due = _day(row.get("due_on"))
    reasons: list[str] = []
    if not closed:
        if due and due < today.isoformat():
            reasons.append("overdue")
        if wait and wait != "owner" and not due and days >= POLICY["longWaitDays"]:
            reasons.append("long")
        if wait == "owner":
            reasons.append("owner")
    return {"state": state, "wait": wait, "days": days, "due": due, "reasons": reasons}


def folder_no(party_id: str | None) -> str:
    m = re.search(r":P?(\d+)", party_id or "")
    return m.group(1) if m else "none"


def check_name(row: dict) -> str:
    """社＋用件。社名は入れない（check_name はほかの画面からも読める）"""
    return f"partner:{folder_no(row.get('party_id'))}:{str(row['id'])[:8]}"


# 見張り ---------------------------------------------------------------------------

def load_matters(sb) -> list[dict]:
    return sb.table("comm_items").select(COLS).not_.is_("payload->matter", "null").order("occurred_at").limit(1000).execute().data or []


def load_links(sb, ids: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if ids:
        for r in (sb.table("comm_links").select("item_id,target_id").eq("target_type", "todoist_task")
                  .in_("item_id", ids).execute().data or []):
            out.setdefault(str(r["item_id"]), []).append(str(r["target_id"]))
    return out


ENV_FILES = (Path.home() / "git-repos/.env.jarvis_private", Path(__file__).resolve().parents[1] / ".env.jarvis_private")


def todoist_token(files: tuple[Path, ...] = ENV_FILES) -> str:
    """読むだけに使う鍵。共通の _load_env_file は Supabase の分しか読まないので、ここで同じファイルから拾う（値は出さない）。

    松野さんの個人プロジェクトのタスクは分身の鍵では見えない（404）ので、OWNER を先に使う。
    """
    names = ("TODOIST_API_TOKEN_OWNER", "TODOIST_API_TOKEN")
    found = {k: os.environ[k] for k in names if os.environ.get(k)}
    path = next((f for f in files if f.is_file()), None)
    for line in path.read_text(encoding="utf-8").splitlines() if path else []:
        k, eq, v = line.strip().partition("=")
        k = k.replace("export ", "").strip()
        if eq and k in names:
            found.setdefault(k, v.strip().strip('"').strip("'"))
    return next((found[k].strip() for k in names if found.get(k, "").strip()), "")


def read_todoist(task_id: str) -> bool:
    """完了していれば True。読めなければ例外（0件や未完了と混ぜない）。"""
    token = todoist_token()
    if not token or not re.fullmatch(r"[A-Za-z0-9]+", task_id):
        raise RuntimeError("Todoist を読む設定が無い")
    req = urllib.request.Request(f"https://api.todoist.com/api/v1/tasks/{task_id}", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=8) as r:  # noqa: S310
        return bool(json.load(r)["checked"])


def _date_of(iso: str) -> date:
    return datetime.fromisoformat(iso).astimezone(JST).date()


def decide(row: dict, ev: dict, prev: dict | None, now: datetime) -> tuple[str, dict | None, bool]:
    """(記録の状態, 知らせた記録, 今回知らせるか)。prev は同じ用件の一番新しい記録の metrics.notified。"""
    if not ev["reasons"]:
        return "ok", None, False
    key = ":".join([check_name(row), "+".join(ev["reasons"]), ev["due"] or "-"])
    at = now.isoformat()
    if not prev or prev.get("key") != key:
        return "miss", {"key": key, "first_at": at, "last_at": at, "count": 1}, True
    last = _date_of(prev["last_at"])
    followed = any(str(f.get("at") or "")[:10] >= last.isoformat() for f in matter_of(row).get("followups") or [])
    if prev["count"] >= 2:
        return "escalated", prev, False
    if not followed and (now.date() - last).days >= POLICY["remindAfterDays"]:
        return "escalated", {**prev, "last_at": at, "count": 2}, True
    return "miss", prev, False


def watch(sb, now: datetime, *, apply: bool, todoist: Callable[[str], bool] = read_todoist) -> str:
    """用件を1回見て記録し、知らせる文を返す（知らせる物が無ければ空）。例外は呼び出し側で受ける。"""
    today = now.date()
    rows = load_matters(sb)
    links = load_links(sb, [str(r["id"]) for r in rows])
    prior = (sb.table("integrity_checks").select("id,check_date,check_name,status,metrics,fixed_at")
             .eq("check_group", GROUP).order("check_date", desc=True).limit(1000).execute().data or [])
    latest: dict[str, dict] = {}
    for p in prior:
        latest.setdefault(p["check_name"], p)
    out, fixed, tell = [], [], []
    for r in rows:
        name, ev, m = check_name(r), evaluate(r, today), matter_of(r)
        prev = ((latest.get(name) or {}).get("metrics") or {}).get("notified")
        status, notified, now_tell = decide(r, ev, prev, now)
        snaps = []
        for tid in links.get(str(r["id"]), []):
            try:
                snaps.append({"id": tid, "ok": True, "checked": todoist(tid), "at": now.astimezone(timezone.utc).isoformat()})
            except Exception:  # noqa: BLE001 — 読めないことを記録に残し、画面で「読めません」と出す
                snaps.append({"id": tid, "ok": False, "at": now.astimezone(timezone.utc).isoformat()})
        owner = m.get("owner") or DEFAULT_OWNER
        why = "・".join(REASON[x] for x in ev["reasons"])
        detail = f"{WAIT.get(ev['wait'] or '', ev['state'])} {ev['days']}日" + (f"・期限 {ev['due']}" if ev["due"] else "") + (f"・{why}" if why else "")
        out.append({"check_date": today.isoformat(), "check_group": GROUP, "check_name": name, "status": status,
                    "detail": detail, "owner_bot": owner if ev["reasons"] else None, "auto_fixed": False,
                    "metrics": {"item_id": str(r["id"]), **ev, "notified": notified, "todoist": snaps},
                    "updated_at": now.isoformat()})
        if status == "ok":
            fixed += [p["id"] for p in prior if p["check_name"] == name and p["check_date"] < today.isoformat()
                      and p["status"] in ("miss", "escalated") and not p.get("fixed_at")]
        if now_tell:
            again = "【フォローの記録がまだ無い・2回目で最後】" if notified and notified["count"] == 2 else ""
            tell.append(f"- {again}{m.get('label') or name}：{detail}（担当 {owner}）\n"
                        f"  次の一手: {m.get('next') or '未定'}\n  記録: scripts/jarvis_partner_matter.py followup {r['id']}")
    if apply and out:
        sb.table("integrity_checks").upsert(out, on_conflict="check_date,check_name").execute()
        if fixed:
            sb.table("integrity_checks").update({"fixed_at": now.isoformat(), "updated_at": now.isoformat()}).in_("id", fixed).execute()
    if not tell:
        return ""
    return "\n".join([
        f"パートナーの止まり：{len(tell)} 件", *tell,
        "担当への頼み：根拠（台帳のやり取り・Orca・Todoist）を確かめ、次の一手を進めて、結果を上の followup で残す。"
        "外への連絡は下書きまで（送るのは松野さんの了承後）。Todoist の新規・開き直し・完了はしない。"
        "本人の判断待ちは松野さんに1回だけ聞く。"])


# 書く道具 --------------------------------------------------------------------------

def _get(sb, item_id: str) -> dict:
    rows = sb.table("comm_items").select(COLS).eq("id", item_id).execute().data or []
    if len(rows) != 1:
        raise SystemExit(f"台帳にこの行が無い: {item_id}")
    return rows[0]


def plan(row: dict, args: argparse.Namespace, now: datetime) -> dict[str, Any]:
    """今の行から、書き換える欄だけを作る。payload のほかの中身は残す。"""
    m = dict(matter_of(row))
    patch: dict[str, Any] = {}
    if args.cmd != "set" and not m:
        raise SystemExit("用件として登録されていない行（先に set）")
    if args.cmd == "confirm":
        m["confirmed"] = {"at": now.date().isoformat(), "by": args.by, "basis": args.basis}
        m["wait"] = None
        patch["work_status"] = "done"
    else:
        for k in ("label", "next", "owner", "since"):
            if getattr(args, k, None):
                m[k] = getattr(args, k)
        if args.wait:
            m["wait"] = None if args.wait == "none" else args.wait
        if args.due:
            patch["due_on"] = None if args.due == "none" else date.fromisoformat(args.due).isoformat()
    if args.cmd == "set":
        if args.orca:
            m["orca"] = [{"bot": b, "n": int(n)} for b, n in (o.rsplit(":", 1) for o in args.orca)]
        if args.status:
            patch["work_status"] = args.status
            m.pop("confirmed", None)  # 開き直したら、前に確かめた根拠は使わない
        if args.party:
            patch.update(party_id=args.party, category="partner")
        if not m.get("label"):
            raise SystemExit("--label が要る")
    if args.cmd == "followup":
        m["followups"] = [*(m.get("followups") or []), {"at": now.isoformat(timespec="seconds"), "by": args.by, "result": args.result}]
    patch["payload"] = {**(row.get("payload") or {}), "matter": m}
    return patch


def main(argv: list[str] | None = None, *, sb=None, now: datetime | None = None, state_dir: Path = STATE_DIR) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for cmd in ("set", "followup", "confirm"):
        p = sub.add_parser(cmd)
        p.add_argument("id")
        p.add_argument("--apply", action="store_true")
        if cmd != "confirm":
            p.add_argument("--next")
            p.add_argument("--due", help="YYYY-MM-DD（none で消す）")
            p.add_argument("--wait", choices=[*WAIT, "none"])
        if cmd != "set":
            p.add_argument("--by", required=True)
        if cmd == "set":
            for f in ("--label", "--owner", "--since", "--party"):
                p.add_argument(f)
            p.add_argument("--status", choices=["needs_reply", "drafted", "waiting"], help="完了は confirm（根拠が要る）")
            p.add_argument("--orca", action="append", help="<ボットid>:<番号>")
            p.add_argument("--todoist", action="append", default=[])
        elif cmd == "followup":
            p.add_argument("--result", required=True)
        else:
            p.add_argument("--basis", required=True)
    args = ap.parse_args(argv)
    now = now or datetime.now(JST)
    if sb is None:
        _load_env_file()
        sb = supabase_client()
    if sb is None:
        print("Supabase の設定が読めない")
        return 2
    if args.cmd == "list":
        for r in load_matters(sb):
            ev = evaluate(r, now.date())
            print(json.dumps({"id": r["id"], "check": check_name(r), "label": matter_of(r).get("label"), **ev}, ensure_ascii=False))
        return 0
    row = _get(sb, args.id)
    patch = plan(row, args, now)
    if args.cmd == "set" and not matter_of(row) and len(load_matters(sb)) >= POLICY["trialMaxMatters"]:
        print(f"試しは {POLICY['trialMaxMatters']} 件まで（data/partnerMatterPolicy.json）")
        return 2
    links = load_links(sb, [str(row["id"])]).get(str(row["id"]), [])
    before = {**{k: row.get(k) for k in patch}, "todoist": links}
    add = [t for t in getattr(args, "todoist", []) if t not in links]
    print(json.dumps({"before": before, "after": {**patch, "todoist": links + add}}, ensure_ascii=False, indent=1))
    if not args.apply:
        print("（見るだけ：書いていない。書く時は --apply）")
        return 0
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    backup = state_dir / f"before_{now:%Y%m%d_%H%M%S}_{args.cmd}_{str(row['id'])[:8]}.json"
    backup.write_text(json.dumps({"id": row["id"], **before}, ensure_ascii=False, indent=1), encoding="utf-8")
    backup.chmod(0o600)
    sb.table("comm_items").update(patch).eq("id", row["id"]).execute()
    if add:
        sb.table("comm_links").insert([{"item_id": row["id"], "target_type": "todoist_task", "target_id": t, "role": "matter"} for t in add]).execute()
    again = _get(sb, str(row["id"]))
    ok = all(again.get(k) == v for k, v in patch.items()) and set(add) <= set(load_links(sb, [str(row["id"])]).get(str(row["id"]), []))
    print(f"{'書いて読み直した: 一致' if ok else '読み直しが一致しない'}（控え {backup}）")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
