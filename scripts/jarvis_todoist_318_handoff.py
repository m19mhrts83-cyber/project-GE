#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""318 Todoist消化係 Phase 2 の部品 — ②を /313/bulk へ、③を 312「今週の9件」へ、本人回答の取り込み、通知・報告の案.

FlowForge flow_HMy15MUxWiSpw5QgAPYa_8e4 のノード対応:
- node_human_review（/313/bulk で判断）… build_bulk_cards → sync_meta.todoist_318_bulk_queue
    既存の scripts/jarvis_todoist_cleanup_bulk.py（GHA 30分ごと）が snapshot に混ぜて画面に出す。
    松野さんの選択は既存どおり owner_decisions（surface=todoist_313, target_type=todoist_task）に残る。
    → fetch_owner_answers で読み戻し、318 の判断履歴へ入れて次回に再判定する。
- ③本人作業 … build_weekly_handoff → sync_meta.todoist_318_weekly_handoff
    既存の scripts/jarvis_todoist_weekly_pick.py（土曜 07:00 の snapshot）が候補に入れ、理由「318: 本人の操作が要る」を付ける。
- node_znkxTG8H（#consult は件数1行・2026-12-21〜。② の答えは DM が主）／end（#ai-hub 報告）… consult_text／hub_report_text（案。送るのはフラグを付けた時だけ）

313 との二重質問の防止（同じタスクは片方だけ）:
- 313 の 20:00 片付けが直近 36 時間に出した件は、318 は /313/bulk に載せない（313 の質問中）
- 318 が /313/bulk に載せた（published=true の）件は、313 の片付けが出さない（jarvis_todoist_313_cleanup.collect_items）
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

QUEUE_KEY = "todoist_318_bulk_queue"
HANDOFF_KEY = "todoist_318_weekly_handoff"
ANSWER_SURFACE = "todoist_313"
ANSWER_DAYS = 30  # この日数以内の本人回答を読む
ASKED_313_HOURS = 36  # 313 の片付けがこの時間内に出した件は 318 から聞かない
QUEUE_STALE_DAYS = 3  # cleanup_bulk 側: これより古いキューは 318 が止まったとみなして出さない
HANDOFF_STALE_DAYS = 8  # weekly_pick 側: 週をまたいだ古い受け渡しは使わない
BULK_PATH = "/313/bulk"
HANDOFF_REASON_TAG = "handoff_318"
HANDOFF_REASON_TEXT = "318: 本人の操作が要る"
HANDOFF_LARGE_TEXT = "318: 大規模（週次で進め方を決める）"
ACTION_TEXT = {"close": "完了", "drop": "削除", "reschedule": "日を変える", "defer": "残す", "keep": "残す"}

SbFn = Callable[..., Any]


# ---------------------------------------------------------------------------
# 本人回答（owner_decisions）
# ---------------------------------------------------------------------------


def fetch_owner_answers(sb: SbFn, now: datetime) -> dict[str, dict[str, str]]:
    """surface=todoist_313 のタスク判断（/313/bulk・20:00 のボタン）を task_id ごとに最新1件。

    読めなければ例外のまま上げる（呼び出し側で安全停止。読取失敗を「回答なし」と扱わない）。
    """
    since = (now - timedelta(days=ANSWER_DAYS)).isoformat()
    rows = sb(
        "owner_decisions",
        params={
            "select": "id,action,target_id,decided_at",
            "surface": f"eq.{ANSWER_SURFACE}",
            "target_type": "eq.todoist_task",
            "decided_at": f"gte.{since}",
            "order": "decided_at.asc",
            "limit": "2000",
        },
    )
    if not isinstance(rows, list):
        raise ValueError("owner_decisions の応答の形が想定外")
    out: dict[str, dict[str, str]] = {}
    for r in rows:
        tid = str(r.get("target_id") or "")
        if not tid:
            continue
        out[tid] = {
            "action": str(r.get("action") or ""),
            "decided_at": str(r.get("decided_at") or ""),
            "decision_id": str(r.get("id") or ""),
        }
    return out


# ---------------------------------------------------------------------------
# 313 の 20:00 片付けとの重なり
# ---------------------------------------------------------------------------


def asked_by_313(path: Path, now: datetime) -> set[str] | None:
    """313 の片付けが直近に出した task_id。ファイルが無い＝出していない（空集合）。壊れている＝分からない（None）。"""
    if not path.is_file():
        return set()
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        at = datetime.fromisoformat(str(d.get("at") or ""))
    except Exception:  # noqa: BLE001
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=now.tzinfo)
    if now - at > timedelta(hours=ASKED_313_HOURS):
        return set()
    return {str(x.get("task_id")) for x in (d.get("items") or []) if isinstance(x, dict) and x.get("task_id")}


WEEKLY_313_DAYS = 8  # 313 週の整理（金曜）が /313/bulk に載せた件は、次の金曜まで 318 から聞かない


def asked_by_313_weekly(path: Path, now: datetime) -> set[str] | None:
    """313 週の整理が /313/bulk に載せた task_id（8日以内）。ファイルが無い＝出していない。壊れている＝分からない（None）。"""
    if not path.is_file():
        return set()
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        at = datetime.fromisoformat(str(d.get("at") or ""))
    except Exception:  # noqa: BLE001
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=now.tzinfo)
    if now - at > timedelta(days=WEEKLY_313_DAYS):
        return set()
    return {str(x) for x in (d.get("b_ids") or []) if x}


def published_queue_ids(path: Path) -> set[str]:
    """313 片付け側で使う: 318 が /313/bulk に実際に載せた件。無い・壊れている・未公開なら空。"""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return set()
    if not d.get("published"):
        return set()
    return ({str(c.get("id")) for c in (d.get("cards") or []) if isinstance(c, dict) and c.get("id")}
            | {str(x) for x in (d.get("watch_ids") or []) if x})


# ---------------------------------------------------------------------------
# ② → /313/bulk のカード、③ → 今週の9件 の受け渡し
# ---------------------------------------------------------------------------


def _prev_text(row: dict[str, Any]) -> str:
    ans = row.get("owner_answer") or {}
    if not ans.get("action"):
        return ""
    return f"前回: {ACTION_TEXT.get(ans['action'], ans['action'])}（{str(ans.get('decided_at') or '')[:10]}）"


def build_bulk_cards(
    hist_tasks: dict[str, Any], active_by_id: dict[str, dict], asked_313: set[str]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """履歴で ② かつ回答待ち（queue_state=pending）の件を、/313/bulk の CleanupCard と同じ形にする。"""
    cards: list[dict[str, Any]] = []
    n = {"gone": 0, "asked_313": 0, "watch": 0}
    for tid, row in sorted(hist_tasks.items()):
        if row.get("last_category") != "2" or row.get("queue_state") != "pending":
            continue
        t = active_by_id.get(tid)
        if not t:
            n["gone"] += 1
            continue
        if (row.get("watch_ask") or {}).get("state") in WATCH_ACTIVE:
            n["watch"] += 1  # DM で聞いている・保留にした件は /313/bulk に重ねて出さない（ループに見えるため）
            continue
        if tid in asked_313:
            n["asked_313"] += 1
            continue
        due = (t.get("due") or {}).get("date")
        reason = str(row.get("last_reason") or "松野さんの判断が要る")
        cards.append(
            {
                "id": tid,
                "title": str(t.get("content") or ""),
                "sender": "",
                "subject": "",
                "mail_date": "",
                "summary": "",
                "gmail_url": "",
                "due": str(due)[:10] if due else None,
                "added_at": str(t.get("added_at") or "")[:10],
                "age_days": None,
                "suggest": "keep",  # 推奨は「残す（判断して進め方を決める）」。完了・削除は本人が選んだ時だけ
                "why": f"318: {reason}",
                "priority": t.get("priority"),
                "origin": "318",
                "deadline": ((t.get("deadline") or {}).get("date") or None),
                "prev": _prev_text(row),
            }
        )
    return cards, n


def build_weekly_handoff(hist_tasks: dict[str, Any], active_by_id: dict[str, dict]) -> list[dict[str, Any]]:
    """履歴で ③ の件（既存タスクのまま）。312 の週次ピックが読む。題は Todoist から取り直すので持たない。"""
    out = []
    for tid, row in sorted(hist_tasks.items()):
        if tid not in active_by_id:
            continue
        # ① の大規模（--execute-auto の実行前確認で「週次へ」にした件）も、既存タスクのまま週次計画へ
        large1 = row.get("last_category") == "1" and row.get("last_large") and (row.get("work_318") or {}).get("state") == "weekly"
        watch_weekly = ((row.get("watch_ask") or {}).get("state") == "weekly"
                        and row.get("queue_state") == "pending")
        if row.get("last_category") != "3" and not large1 and not watch_weekly:
            continue
        out.append({"id": tid, "reason": "318: DM未回答（週次で判断）" if watch_weekly else HANDOFF_LARGE_TEXT if large1 else HANDOFF_REASON_TEXT,
                    "detail": str(row.get("last_reason") or "")[:120], "kind": "watch_weekly" if watch_weekly else "large" if large1 else "owner",
                    "large": bool(row.get("last_large")), "since": str(row.get("last_evaluated") or "")[:10]})
    return out


WATCH_ACTIVE = ("queued", "asked", "hold", "weekly")  # jarvis_todoist_318_watch_ask.ACTIVE_STATES と同じ


def watch_active_ids(hist_tasks: dict[str, Any], active_by_id: dict[str, dict]) -> list[str]:
    """DM で聞いている・保留にした件（Todoist に残っている物）。313 の週の整理が「318 の待ち」として出さないように渡す。"""
    return sorted(tid for tid, row in hist_tasks.items()
                  if tid in active_by_id and (row.get("watch_ask") or {}).get("state") in WATCH_ACTIVE)


def queue_doc(run_id: str, now: datetime, cards: list[dict[str, Any]], *, published: bool,
              watch_ids: list[str] | None = None) -> dict[str, Any]:
    return {"v": 1, "run_id": run_id, "generated_at": now.isoformat(timespec="seconds"), "published": published, "cards": cards,
            "watch_ids": list(watch_ids or [])}


def handoff_doc(run_id: str, now: datetime, items: list[dict[str, Any]], *, published: bool) -> dict[str, Any]:
    return {"v": 1, "run_id": run_id, "generated_at": now.isoformat(timespec="seconds"), "published": published, "items": items}


def publish(sb: SbFn, key: str, value: dict[str, Any], now: datetime) -> None:
    """sync_meta に置く（既存の snapshot と同じ upsert）。本番 DB への書き込みなので --publish の時だけ呼ぶ。"""
    sb(
        "sync_meta",
        params={"on_conflict": "key"},
        method="POST",
        prefer="resolution=merge-duplicates,return=minimal",
        body={"key": key, "value": json.dumps(value, ensure_ascii=False), "updated_at": now.isoformat()},
    )


# ---------------------------------------------------------------------------
# 既存スクリプト側で使う読み口（cleanup_bulk・weekly_pick）
# ---------------------------------------------------------------------------


def _fresh(doc: Any, now: datetime, days: int) -> bool:
    if not isinstance(doc, dict) or not doc.get("published"):
        return False
    try:
        at = datetime.fromisoformat(str(doc.get("generated_at") or ""))
    except ValueError:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=now.tzinfo)
    return now - at <= timedelta(days=days)


def read_meta(sb: SbFn, key: str) -> Any:
    """sync_meta の値（JSON）。無ければ None。読めない時も None（既存の画面・週次は止めない）。"""
    try:
        rows = sb("sync_meta", params={"select": "value", "key": f"eq.{key}", "limit": "1"}) or []
        if not rows:
            return None
        v = rows[0].get("value")
        return json.loads(v) if isinstance(v, str) else v
    except Exception:  # noqa: BLE001
        return None


def merge_bulk_cards(
    base_cards: list[dict[str, Any]], queue: Any, *, active_by_id: dict[str, dict], held: set[str], now: datetime
) -> list[dict[str, Any]]:
    """cleanup_bulk の snapshot に 318 の②を足す。古い・未公開のキュー、閉じた件、「残す」14日中、重複は出さない。"""
    if not _fresh(queue, now, QUEUE_STALE_DAYS):
        return base_cards
    have = {str(c.get("id")) for c in base_cards}
    extra = []
    for c in queue.get("cards") or []:
        tid = str(c.get("id") or "")
        t = active_by_id.get(tid)
        if not tid or tid in have or tid in held or not t:
            continue
        extra.append({**c, "title": str(t.get("content") or c.get("title") or "")})
    return extra + base_cards  # 318 の判断依頼を先に


def handoff_map(doc: Any, now: datetime) -> dict[str, dict[str, Any]]:
    """weekly_pick 側: 使ってよい受け渡しだけ {task_id: item}。"""
    if not _fresh(doc, now, HANDOFF_STALE_DAYS):
        return {}
    return {str(x.get("id")): x for x in (doc.get("items") or []) if isinstance(x, dict) and x.get("id")}


# ---------------------------------------------------------------------------
# 通知・報告の案（送るのは --send-slack の時だけ）
# ---------------------------------------------------------------------------


def consult_text(
    new_cards: list[dict[str, Any]], total: int, url: str, *,
    pending_cards: list[dict[str, Any]] | None = None, today: date | None = None,
) -> str:
    """#consult へ出す件数1行（2026-12-21 松野さん U3=A）。

    ② の答えは Watch で答えられる DM（答え待ちの番号選択・n13）が主。#consult には題を並べず、
    件数と受け口の1行に判定行を添える。正常な判断待ちは黄、実際の締切が近い件だけ赤。
    既存の待ちも含めて判定し、due（予定日）や滞留日数では赤にしない。
    """
    import yaml  # noqa: PLC0415

    config_path = Path(__file__).resolve().parents[1] / "config" / "todoist_318_notifications.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    days = config["deadline_soon_days"]
    if type(days) is not int or days < 0:
        raise ValueError("deadline_soon_days は0以上の整数が必要")
    today = today or datetime.now(timezone(timedelta(hours=9))).date()
    urgent = 0
    for card in pending_cards if pending_cards is not None else new_cards:
        try:
            deadline = date.fromisoformat(str(card.get("deadline") or "")[:10])
        except ValueError:
            continue  # 不明な締切を推測で赤にしない
        urgent += deadline <= today + timedelta(days=days)
    signal = f"🔴 締切間近・超過 {urgent}件" if urgent else "🟡 判断待ち（処理は正常）"
    return (f"【318 Todoist消化係：判断待ち】新しく{len(new_cards)}件（待ち 合計{total}件）"
            f"｜答えは DM の番号で（Watch で可）｜まとめては <{url}|/313/bulk>\n判定: {signal}")


def stale_report_line(counts: dict[str, int]) -> str:
    return (f"大佐へ回す（30日動きなし）{counts['new'] + counts['continuing']}件"
            f"（新規{counts['new']}・継続{counts['continuing']}）／未確認{counts['unknown']}件")


def slot_report_line(slot: dict[str, Any]) -> str:
    from jarvis_todoist_318_slot import count_line  # noqa: PLC0415

    line = count_line(slot["count"], slot["enabled"])
    if "seen" in slot:  # 枠の件数と見た件数の差が分かるように内訳を出す
        why = "・".join(f"{label}{slot[k]}" for k, label in (
            ("other_assignee", "担当が他の人"), ("unseen_limit", "時間・コメント上限"), ("unreadable", "コメントが読めず保留"),
        ) if slot.get(k))
        line += f"・見た{slot['seen']}件" + (f"（見ていない: {why}）" if why else "")
    return line + (f"／枠の外の締切・繰り返し {slot['notice']}件（寿限無へ知らせる）" if slot.get("notice") else "")


def hub_report_text(run: dict[str, Any]) -> str:
    c = run["counts"]
    sig = {"success": "🟢", "partial": "🟡", "failed": "🔴", "stopped": "⏸"}.get(run["result"], "")
    wa_res = run.get("watch_ask") or {}
    nxt = "DMの返事待ち" if (wa_res.get("summary") or {}).get("open") else "明日10:30"
    lines = [
        f"【318 Todoist消化係：{'定時' if run.get('trigger') == 'schedule' else '手動'}の消化】{sig}{run['result']}"
        f"｜アイテム{item_no()}｜次 {nxt}",
        *([f"（{run['stop_reason']}）"] if run.get("stop_reason") else []),
        f"確認 {c['examined']}／変化なし {c['skipped_unchanged']}／回答取込 {c.get('answered', 0)}",
        f"①{c['cat1']} ②{c['cat2']} ③{c['cat3']}／繰越 {c['carried_over']}",
        f"/313/bulk 待ち {c.get('queued', 0)}／週次へ {c.get('handoff', 0)}",
    ]
    if run.get("slot"):
        lines.append(slot_report_line(run["slot"]))
    if run.get("colonel_stale"):
        lines.append(stale_report_line(run["colonel_stale"]))
    if run.get("done"):
        lines.append(f"済みらしい {c.get('done_likely', 0)}（確認 {c.get('done_checked', 0)}）／古い物 {c.get('picked_old_stale', 0) + c.get('picked_old_nodue', 0)}")
    cmt = run.get("comments") or {}
    if cmt.get("enabled"):
        lines.append(f"【318】コメント {cmt.get('posted', 0)}件／照合待ち {cmt.get('unknown', 0)}")
    if wa_res:
        from jarvis_todoist_318_watch_ask import report_line  # noqa: PLC0415

        lines.append(report_line(wa_res))
    if run.get("errors"):
        lines.append(f"要確認 {len(run['errors'])}件")
    return "\n".join(lines)


def item_no() -> str:
    """報告の1行目のアイテム番号（config/todoist_318_watch_ask.yaml の item_no・差し替えの印）。読めなければ「-」。"""
    try:
        from jarvis_todoist_318_watch_ask import load_config  # noqa: PLC0415

        return load_config()["item_no"]
    except Exception:  # noqa: BLE001
        return "-"
