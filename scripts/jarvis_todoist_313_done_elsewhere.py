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
  --keep 1,3          保存した一覧の番号のうち、本人が「残す」と答えた番号を記録（内容が変わるまで再提示しない）
  --apply --select 1  保存した一覧の番号を task_id に直し、根拠コメントを付けて close
                      （番号なしは何もしない）。閉じないもの（apply_close を直接呼んでも同じ）:
                      confidence=low／期日がまだ先／未完了の子タスクがある親。飛ばして理由を出す:
                      一覧に無い番号／今の候補に無い／一覧の後で内容が変わった。
                      一覧が今日の物でない・読めない時は何も close しない
  --json              候補を JSON で出して終わる（--apply を付けても close しない）
  --author NAME       根拠コメントの書き手（既定は TODOIST_313_AUTHOR、無ければ Jarvis）
  --dry-run           互換のためだけの引数。**--apply を止める働きはない**ので、一緒に付けない
  読む物: Todoist の期日超過〜30日先のタスク（全ページ。期日なし・30日以上先は除く）、
          <パートナー相談フォルダ>/*/5.やり取り.md（更新の新しい順に40件）の、日付つきの送信見出し。
          根拠にするのはタスクを作った日時（added_at）より後の送信だけ（時刻の無い記録は翌日以降）。
          子タスクも1件ずつ別の候補にし、根拠は子ごとに要る。
          フォルダが無ければ候補0件として続ける。

出力:
  .jarvis_state/todoist_313_done_elsewhere.json（候補。リポ基準。--apply では書き換えない）と stdout。
  同じ場所の todoist_313_done_elsewhere_list.json（番号の一覧。--publish・--apply の無い実行だけが書く。
  --keep と --apply の番号はこれを指す。--publish の画面表示には番号を出さない）。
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
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import jarvis_todoist_313_http as http313  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import jarvis_todoist_313_judgment as jd  # noqa: E402
from jarvis_todoist_312_miss_scan import partners_dir  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
STATE = REPO / ".jarvis_state" / "todoist_313_done_elsewhere.json"
# 人が見た番号の一覧。定時の --publish で番号が入れ替わらないよう STATE と分ける
SHOWN = REPO / ".jarvis_state" / "todoist_313_done_elsewhere_list.json"
AHEAD_DAYS = 30


def _token() -> str:
    return (
        os.environ.get("TODOIST_API_TOKEN_OWNER")
        or os.environ.get("TODOIST_API_TOKEN")
        or ""
    ).strip()


def _api(method: str, path: str, body: dict | None = None) -> dict:
    return http313.request(method, path, _token(), body)


def _open_tasks() -> list[dict]:
    """期日超過〜30日先の未完了タスク（日本時間）。期日なし・30日以上先は見ない。"""
    found = http313.fetch_filtered(
        lambda path: _api("GET", path), f"(overdue | today | due before: +{AHEAD_DAYS} days)"
    )
    return http313.due_before(found, datetime.now(JST).date() + timedelta(days=AHEAD_DAYS))


SENT_MARKS = ("自分から送信", "送信（Gmail）")
_ENTRY = re.compile(r"^###\s+(\d{4})[/-](\d{1,2})[/-](\d{1,2})(?:[ T](\d{1,2}):(\d{2}))?")


def _sent_at(heading: str) -> str:
    """送信の見出しの日時（日本時間）。時刻が無ければ日付だけ。日付が無い・送信でなければ空。"""
    found = _ENTRY.match(heading)
    if not found or not any(mark in heading for mark in SENT_MARKS):
        return ""
    y, mo, d, hh, mm = found.groups()
    try:
        if hh is None:
            return date(int(y), int(mo), int(d)).isoformat()
        return datetime(int(y), int(mo), int(d), int(hh), int(mm), tzinfo=JST).isoformat()
    except ValueError:
        return ""


def _yoritoori_send_hits(limit_files: int = 40) -> list[dict]:
    """5.やり取り.md の自分から送信した記録を1件ずつ、弱い手がかりに（ファイルごとに新しい順）。"""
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
        found = []
        for line in text.splitlines():
            at = _sent_at(line)
            if at:
                found.append({"folder": md.parent.name, "path": str(md), "subject": line.strip()[:80], "at": at})
        hits.extend(sorted(found, key=lambda h: h["at"], reverse=True))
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


def _created_at(task: dict) -> datetime | None:
    raw = str(task.get("added_at") or task.get("created_at") or "")
    try:
        at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return at.astimezone(JST) if at.tzinfo else at.replace(tzinfo=JST)


def _after(at: str, created: datetime) -> bool:
    """送信がタスクを作った後か。日付だけの記録は、作った日より後の日だけ。"""
    if len(at) == 10:
        return date.fromisoformat(at) > created.date()
    return datetime.fromisoformat(at) > created


def _evidence(task: dict, hits: list[dict]) -> list[dict]:
    """タスクを作った後の送信で、題が合うもの（相手ごとに新しい1件・最大2件）。作成日が読めなければ無し。"""
    created = _created_at(task)
    if created is None:
        return []
    title = str(task.get("content") or "")
    by_path: dict[str, dict] = {}
    for h in hits:
        if h["path"] not in by_path and _after(h["at"], created) and _match(title, h):
            by_path[h["path"]] = h
    return list(by_path.values())[:2]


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
        matched = _evidence(t, hits)
        if not matched:
            continue
        n += 1
        out.append({
            "n": n,
            "task_id": str(t.get("id") or ""),
            "title": title,
            "labels": labels,
            "due": str((t.get("due") or {}).get("date") or "")[:10],
            "parent_id": str(t.get("parent_id") or ""),
            "evidence": matched,
            "confidence": "medium" if len(matched) >= 2 else "low",
            "fp": jd.fingerprint(t),
        })
        if n >= 15:
            break
    return out


def has_open_children(tid: str) -> bool:
    """未完了の子タスクがあるか。Todoist は親を閉じると子も閉じるので、ある親は閉じない。"""
    cursor = ""
    for _ in range(20):
        q = f"/tasks?parent_id={urllib.parse.quote(tid)}&limit=200"
        d = _api("GET", q + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else ""))
        # 絞り込みが効かず全件が返っても取り違えないよう、parent_id をここでも照合する
        if any(str(t.get("parent_id") or "") == tid and not t.get("checked") for t in d.get("results") or []):
            return True
        cursor = str(d.get("next_cursor") or "")
        if not cursor:
            return False
    return True  # 読み切れない時は閉じない側


def not_yet_due(row: dict, today: date | None = None) -> bool:
    """期日がまだ先（読めない時も先とみなす）。"""
    try:
        due = date.fromisoformat(str(row.get("due") or "")[:10])
    except ValueError:
        return True
    return due > (today or datetime.now(JST).date())


def close_block(row: dict) -> str:
    """この件を閉じてはいけない理由（閉じてよければ空文字）。"""
    if row.get("confidence") == "low":
        return "low（根拠が弱い。番号指定では閉じない）"
    if not_yet_due(row):
        return "期日がまだ先（松野さんが Nody か Todoist で閉じる）"
    if has_open_children(str(row["task_id"])):
        return "未完了の子タスクがある（子は子ごとに根拠を確かめる）"
    return ""


def apply_close(row: dict, author: str) -> bool:
    """1件を閉じる。閉じてはいけない件は何も書かず False（直接呼んでも同じ）。"""
    tid = row["task_id"]
    why = close_block(row)
    if why:
        print(f"  skip #{row.get('n', '-')} {why}: {str(row.get('title') or '')[:40]}")
        return False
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
    return True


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
            {"folder": str(e.get("folder") or ""), "subject": str(e.get("subject") or "")[:80], "at": str(e.get("at") or "")}
            for e in (r.get("evidence") or [])[:3]
        ]
        cards.append({
            "id": r["task_id"],
            "title": r["title"],
            "labels": r.get("labels") or [],
            "confidence": r.get("confidence") or "low",
            "streak_days": r.get("streak_days") or 1,
            "why": "パートナーとのやり取りに、こちらから送った記録がある"
            + ("（期日はまだ先）" if r.get("due") and not_yet_due(r, now.date()) else ""),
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


def load_shown() -> tuple[list[dict], str, str]:
    """番号の一覧の行・作った時刻・番号指定に使えない理由（使えれば空文字）。"""
    try:
        data = json.loads(SHOWN.read_text(encoding="utf-8"))
        rows = [r for r in data["candidates"] if isinstance(r["n"], int) and r["task_id"] and r["fp"]]
        at = str(data["at"])
        saved_on = datetime.fromisoformat(at).astimezone(JST).date()
    except (OSError, ValueError, KeyError, TypeError):
        return [], "", "保存した一覧が無いか読めない"
    if saved_on != datetime.now(JST).date():
        return rows, at, f"保存した一覧が古い（{saved_on.isoformat()}）"
    return rows, at, ""


def keep_saved_numbers(rows: list[dict], saved: list[dict]) -> None:
    """今の行に一覧の番号を付ける。一覧に無い件は後ろの番号にする。"""
    numbers = {r["task_id"]: r["n"] for r in saved}
    last = max(numbers.values(), default=0)
    for r in rows:
        if r["task_id"] in numbers:
            r["n"] = numbers[r["task_id"]]
        else:
            last += 1
            r["n"] = last
    rows.sort(key=lambda r: r["n"])


def resolve_numbers(nums: set[int], saved: list[dict], rows: list[dict]) -> list[dict]:
    """一覧の番号 → task_id → 今の候補。合わない分は飛ばして理由を出す。"""
    by_n = {r["n"]: r for r in saved}
    current = {r["task_id"]: r for r in rows}
    targets: list[dict] = []
    for n in sorted(nums):
        old = by_n.get(n)
        if old is None:
            print(f"  skip #{n} 保存した一覧に無い番号")
        elif old["task_id"] not in current:
            print(f"  skip #{n} 今の候補に無い: {str(old.get('title') or '')[:40]}")
        elif current[old["task_id"]]["fp"] != old["fp"]:
            print(f"  skip #{n} 一覧の後で内容が変わった: {str(old.get('title') or '')[:40]}")
        else:
            targets.append(current[old["task_id"]])
    return targets


def keep_selected(select: str) -> int:
    saved, at, _ = load_shown()
    if not at:
        print("❌ 保存した一覧が読めません（引数なしで出し直す）", file=sys.stderr)
        return 2
    nums = {int(x) for x in re.findall(r"\d+", select)}
    judgments = jd.load_judgments()
    done = 0
    for r in saved:
        if r["n"] in nums:
            jd.record_keep(judgments, str(r["task_id"]), str(r["fp"]), run=at)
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

    saved, _, unusable = load_shown() if args.apply else ([], "", "")
    judgments = jd.load_judgments()
    rows = propose(judgments)
    days_by_id = jd.update_streak(judgments, [r["task_id"] for r in rows])
    for r in rows:
        r["streak_days"] = days_by_id.get(r["task_id"], 1)
    line = jd.streak_line(days_by_id)
    jd.save_judgments(judgments)
    jd.stamp_run(digest_at=False)
    if args.apply:
        keep_saved_numbers(rows, saved)
    else:
        doc = json.dumps(
            {
                "at": datetime.now(JST).isoformat(timespec="seconds"),
                "candidates": rows,
                "streak_line": line,
            },
            ensure_ascii=False,
            indent=2,
        ) + "\n"
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(doc, encoding="utf-8")
        if not args.publish:
            SHOWN.parent.mkdir(parents=True, exist_ok=True)
            SHOWN.write_text(doc, encoding="utf-8")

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
        number = "-" if args.publish and not args.apply else f"#{r['n']}"
        print(
            f"  {number} [{r['confidence']}] {r['title'][:50]} "
            f"← {ev0.get('folder','')}"
        )

    if not args.apply:
        if args.publish:
            print("番号で選ぶ時は、引数なしで一覧を出してから")
            return 0
        print("了承後: --apply --select 1,2（low・期日前・子が残る親は閉じない）")
        return 0

    nums = {int(x) for x in re.findall(r"\d+", args.select)}
    if nums and unusable:
        print(f"⚠️ {unusable}ので何も close しない。引数なしで一覧を出し直してから選ぶ")
        return 1
    # 子を先に閉じる（子が全部閉じれば、同じ指定の親は閉じられる）
    targets = resolve_numbers(nums, saved, rows)
    parents = {r.get("parent_id") for r in targets}
    for r in sorted(targets, key=lambda r: r["task_id"] in parents):
        apply_close(r, args.author)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
