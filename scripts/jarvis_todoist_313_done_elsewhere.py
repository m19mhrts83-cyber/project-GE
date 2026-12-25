#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""313 ループB' — 外で済んだ検知 → Todoist 根拠コメント＋close 候補.

何をする物か:
  パートナーとのやり取り（5.やり取り.md）に「こちらから送った」記録があるのに、Todoist に残っている
  タスクを候補として並べる。題とフォルダ名・件名の言葉を突き合わせるだけで、AI は呼ばない。
  既定は提案のみ。close するのは --apply --select で番号を指定した分だけ。

入力:
  引数なし（既定）    候補を集め、状態ファイルに保存して画面に出す（最大15件）
  --publish           候補を Supabase の sync_meta（key=todoist_313_close_leak）にも置く（Nody の閉じ漏れタブ）。
                      Mac 内のパスは載せない。Todoist には触らない
  --keep 1,3          直近の候補のうち、本人が「残す」と答えた番号を記録（内容が変わるまで再提示しない）
  --apply --select 1  その番号に根拠コメントを付けて close（confidence=low は飛ばす。番号なしは何もしない）
  --json              候補を JSON で出して終わる（--apply を付けても close しない）
  --author NAME       根拠コメントの書き手（既定は TODOIST_313_AUTHOR、無ければ Jarvis）
  --dry-run           互換のためだけの引数。**--apply を止める働きはない**ので、一緒に付けない
  読む物: Todoist の期日超過〜30日先のタスク（最大200件）、
          <パートナー相談フォルダ>/*/5.やり取り.md（更新の新しい順に40件・末尾80行）。
          フォルダが無ければ候補0件として続ける。

出力:
  .jarvis_state/todoist_313_done_elsewhere.json（候補。リポ基準）と stdout。
  同じ場所の todoist_313_judgments.json（残す・連続日数）と todoist_313_digest.json（実行時刻）も更新する。
  close した時は判断ログ（jarvis_owner_decision_log）に1行。
  終了コード: 0=成功／1=--publish の失敗、または --keep で記録0件／2=トークン未設定、または直近の候補が読めない。

設定（秘密の値はコード・ログに出さない。雛形は config/personal.example.env）:
  置き場は 環境変数 → .env.jarvis_private の順に読む（312 拾い漏れと同じ partners_dir）。他の環境ではここを変える
    YORITOORI_BASE_PATH       パートナー相談フォルダそのもの
    JARVIS_ONEDRIVE_ROOT      OneDrive の根（上が無い時。無ければホーム直下の従来の場所）
  次は環境変数だけ（.env 二層を source してから実行する。launchd の runner は source 済み）
    TODOIST_API_TOKEN_OWNER   Todoist の本人権限トークン（無ければ TODOIST_API_TOKEN）
    TODOIST_313_AUTHOR        根拠コメントの書き手（任意）
    JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY  --publish の置き先

画面:
  ブラウザ・Selenium は使わない（selenium_env は Python の置き場の名前だけ）。画面なし・ロック中でも動く。

実行例:
  cd <リポ> && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_313_done_elsewhere.py
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_313_done_elsewhere.py --publish

テスト: scripts/tests/test_jarvis_todoist_313_done_elsewhere.py（設定・照合・各コマンド。ネットなし）
        scripts/tests/test_todoist_313_close_leak.py（画面に出す形）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import jarvis_todoist_313_http as http313  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_todoist_313_judgment as jd  # noqa: E402
from jarvis_todoist_312_miss_scan import partners_dir  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
STATE = REPO / ".jarvis_state" / "todoist_313_done_elsewhere.json"


def _token() -> str:
    return (
        os.environ.get("TODOIST_API_TOKEN_OWNER")
        or os.environ.get("TODOIST_API_TOKEN")
        or ""
    ).strip()


def _api(method: str, path: str, body: dict | None = None) -> dict:
    return http313.request(method, path, _token(), body)


def _open_tasks() -> list[dict]:
    # 期日超過＋今後30日（フィルタは URL エンコード必須）
    filt = urllib.parse.quote("(overdue | today | due before: +30 days)", safe="")
    raw = _api("GET", f"/tasks?filter={filt}&limit=200")
    items = raw.get("results", raw) if isinstance(raw, dict) else raw
    return list(items or [])


def _yoritoori_send_hits(limit_files: int = 40) -> list[dict]:
    """5.やり取り.md 末尾の自分から送信を弱い手がかりに。"""
    hits: list[dict] = []
    partners = partners_dir()
    if not partners.is_dir():
        return hits
    files = sorted(partners.glob("*/5.やり取り.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    for md in files[:limit_files]:
        try:
            text = md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # 末尾 80 行だけ
        tail = "\n".join(text.splitlines()[-80:])
        if "自分から送信" not in tail and "送信（Gmail）" not in tail:
            continue
        folder = md.parent.name
        # 件名っぽい行
        subj = ""
        for line in reversed(tail.splitlines()):
            if line.startswith("件名:") or line.startswith("### "):
                subj = line.strip()[:80]
                break
        hits.append({
            "folder": folder,
            "path": str(md),
            "subject": subj,
            "mtime": datetime.fromtimestamp(md.stat().st_mtime, JST).isoformat(),
        })
    return hits


def _match(task_title: str, hit: dict) -> bool:
    t = task_title.lower()
    blob = f"{hit.get('folder','')} {hit.get('subject','')}".lower()
    # フォルダ名の社名部分
    name = re.sub(r"^P?\d+_", "", hit.get("folder") or "")
    if name and len(name) >= 2 and name.lower() in t:
        return True
    # 共有キーワード（弱い）
    for kw in re.findall(r"[\u3040-\u30ff\u4e00-\u9fff]{3,}", task_title):
        if kw in blob:
            return True
    return False


def propose(judgments: dict | None = None) -> list[dict]:
    tasks = _open_tasks()
    if judgments:
        tasks, _ = jd.filter_kept(tasks, judgments)
    hits = _yoritoori_send_hits()
    out: list[dict] = []
    n = 0
    for t in tasks:
        title = str(t.get("content") or "")
        labels = [str(x) for x in (t.get("labels") or [])]
        # 要判断は候補にしない
        if re.search(r"要ボス|要確認", title):
            continue
        matched = [h for h in hits if _match(title, h)][:2]
        if not matched:
            continue
        n += 1
        out.append({
            "n": n,
            "task_id": str(t.get("id") or ""),
            "title": title,
            "labels": labels,
            "evidence": matched,
            "confidence": "medium" if len(matched) >= 2 else "low",
            "fp": jd.fingerprint(t),
        })
        if n >= 15:
            break
    return out


def apply_close(row: dict, author: str) -> None:
    tid = row["task_id"]
    ev = row.get("evidence") or []
    lines = [
        f"【{author}】タスク完了したよ（外で済んだ・検知）",
        "サマリ: 313 done_elsewhere — やり取り送信痕跡と照合",
    ]
    for e in ev:
        lines.append(f"- 根拠: {e.get('folder')} / {e.get('subject','')[:60]}")
        lines.append(f"  path: {e.get('path')}")
    lines.append(f"アウトプット:\n- [該当](https://app.todoist.com/app/task/{tid})")
    comment = "\n".join(lines)[:1900]
    _api("POST", "/comments", {"task_id": tid, "content": comment})
    _api("POST", f"/tasks/{tid}/close", {})
    try:
        from jarvis_owner_decision_log import log_owner_decision

        log_owner_decision(
            surface="todoist_313",
            action="close",
            source="done_elsewhere",
            employee="313",
            target_type="todoist_task",
            target_id=tid,
            subject=str(row.get("title") or "")[:500],
            note="外で済んだ・検知",
            payload={
                "kind": "done_elsewhere",
                "reason_tags": ["外で済んだ"],
                "evidence": ev[:5],
            },
        )
    except Exception as e:  # noqa: BLE001
        print(f"  owner_decisions soft-fail: {e}", file=sys.stderr)
    print(f"  closed {tid} {row['title'][:40]}")


SNAPSHOT_KEY = "todoist_313_close_leak"
HOLD_DAYS = 28  # Nody で「残す」を選んだ件はこの日数は出さない（cleanup_bulk と同じ）


def _sb():
    import jarvis_todoist_312_collect as c  # noqa: PLC0415

    return c.sb


def nody_held_ids(sb, now: datetime) -> set[str]:
    """Nody（/313?tab=misses など）で最近「残す」を選んだタスク。"""
    since = (now - timedelta(days=HOLD_DAYS)).isoformat()
    rows = sb("owner_decisions", params={
        "select": "target_id", "surface": "eq.todoist_313", "action": "eq.defer",
        "target_type": "eq.todoist_task", "decided_at": f"gte.{since}", "limit": "2000",
    }) or []
    return {str(r["target_id"]) for r in rows}


def snapshot_doc(rows: list[dict], *, now: datetime, held: set[str]) -> dict:
    """画面（Nody 313 閉じ漏れ）に出す形。ローカルのパスは載せない（フォルダ名・件名・日時だけ）。"""
    cards = []
    for r in rows:
        if r["task_id"] in held:
            continue
        ev = [
            {"folder": str(e.get("folder") or ""), "subject": str(e.get("subject") or "")[:80], "at": str(e.get("mtime") or "")}
            for e in (r.get("evidence") or [])[:3]
        ]
        cards.append({
            "id": r["task_id"],
            "title": r["title"],
            "labels": r.get("labels") or [],
            "confidence": r.get("confidence") or "low",
            "streak_days": r.get("streak_days") or 1,
            "why": "パートナーとのやり取りに、こちらから送った記録がある",
            "evidence": ev,
        })
    return {"v": 1, "generated_at": now.isoformat(timespec="seconds"), "source": "done_elsewhere", "total": len(cards), "cards": cards}


def publish(rows: list[dict], *, now: datetime) -> int:
    """検知結果を sync_meta に置く（Nody の 313「閉じ漏れ」タブとバッジが読む）。Todoist には触らない。"""
    sb = _sb()
    held = nody_held_ids(sb, now)
    doc = snapshot_doc(rows, now=now, held=held)
    sb("sync_meta", params={"on_conflict": "key"}, method="POST", prefer="resolution=merge-duplicates,return=minimal", body={
        "key": SNAPSHOT_KEY, "value": json.dumps(doc, ensure_ascii=False), "updated_at": now.isoformat(),
    })
    print(f"📎 313 閉じ漏れ: {doc['total']} 件を Nody へ（残す {len(held & {r['task_id'] for r in rows})} 件は除外）")
    return doc["total"]


def keep_selected(select: str) -> int:
    try:
        saved = json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        print("❌ 直近の候補 state が読めません", file=sys.stderr)
        return 2
    nums = {int(x) for x in re.findall(r"\d+", select)}
    judgments = jd.load_judgments()
    done = 0
    for r in saved.get("candidates") or []:
        if r.get("n") in nums and r.get("fp"):
            jd.record_keep(judgments, str(r["task_id"]), str(r["fp"]), run=str(saved.get("at") or ""))
            done += 1
    jd.save_judgments(judgments)
    print(f"📎 313: 「残す」{done}件を記録（内容が変わるまで再提示しません）")
    return 0 if done else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="互換（既定が提案のみ）")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--select", default="")
    ap.add_argument("--author", default=os.environ.get("TODOIST_313_AUTHOR") or "Jarvis")
    ap.add_argument("--json", action="store_true")
    ap.add_argument(
        "--keep",
        default="",
        help="本人が「残す」と答えた番号。内容が変わるまで再提示しない（Todoist には触らない）",
    )
    ap.add_argument(
        "--publish",
        action="store_true",
        help="検知結果を sync_meta.todoist_313_close_leak に置く（Nody の閉じ漏れタブ）。Todoist には触らない",
    )
    args = ap.parse_args(argv)

    if args.keep:
        return keep_selected(args.keep)

    if not _token():
        print("❌ TODOIST_API_TOKEN 未設定", file=sys.stderr)
        return 2

    judgments = jd.load_judgments()
    rows = propose(judgments)
    days_by_id = jd.update_streak(judgments, [r["task_id"] for r in rows])
    for r in rows:
        r["streak_days"] = days_by_id.get(r["task_id"], 1)
    line = jd.streak_line(days_by_id)
    jd.save_judgments(judgments)
    jd.stamp_run(digest_at=False)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(
        json.dumps(
            {
                "at": datetime.now(JST).isoformat(timespec="seconds"),
                "candidates": rows,
                "streak_line": line,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    if args.publish:
        try:
            publish(rows, now=datetime.now(JST))
        except Exception as e:  # noqa: BLE001
            print(f"❌ 313 閉じ漏れ: Nody へ置けませんでした: {e}", file=sys.stderr)
            return 1

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    print(f"📎 313 外で済んだ候補: {len(rows)} 件")
    if line:
        print(line)
    for r in rows:
        ev0 = (r.get("evidence") or [{}])[0]
        print(
            f"  #{r['n']} [{r['confidence']}] {r['title'][:50]} "
            f"← {ev0.get('folder','')}"
        )

    if not args.apply:
        print("了承後: --apply --select 1,2（low は慎重に）")
        return 0

    nums = {int(x) for x in re.findall(r"\d+", args.select)}
    for r in rows:
        if r["n"] not in nums:
            continue
        if r["confidence"] == "low":
            print(f"  skip low #{r['n']}（明示が必要なら confidence 無視で再実行）")
            continue
        apply_close(r, args.author)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
