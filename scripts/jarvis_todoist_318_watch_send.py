#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""318 答え待ちDMの送り役（ラス隊長の Orca 定時から呼ぶ）— 318 が作った問いを、ボット自身の Slack アプリで送る.

`orca slack post` はボットのチャット・automation の回からしか打てない（launchd からは送れない）ので2段にする:
  1. 毎朝 10:30 の 318（launchd・AI なし）が問いのカードを .jarvis_state/todoist_318/watch_outbox.json に置く
  2. ラス隊長の Orca 定時がこのスクリプトを呼ぶ:
       check   … 未送信の問いがあるか、返信の確認が前回から reply_check_min_hours 以上あいていれば exit 0。
                 どちらも無ければ exit 1（AI を起こさない。10分おきに毎回起きて週100回になっていた・2026-12-26 314）
       send    … 週1回のまとめ（cadence: weekly・2027-01-03〜）は `orca slack post "#consult" --text-file …` で1通、
                 前のやり方（daily）は1件ずつ `orca slack post user:<松野さん> --card-file …`。watch_sent.json に問いごとの印を付ける
                送る直前に聞く前の確認（jarvis_todoist_318_ask_once: ほかの担当の【質問予定】・質問台帳）を通し、
                自分の【質問予定】を Todoist にコメントしてから送る（書けなければ送らない）
       replies … 送った問いのスレッドを `orca slack read <ref>` で読み、番号・言葉の返事（Watch の声も）を
                 ボタンと同じ表 watch_ask_picks に入れる（送信見送り中・週次移行後も、未回答の問いを読む）
       answer  … 1件を手で入れる（返事で起こされた時など）: ボタンと同じ表 watch_ask_picks に入れる
  翌朝の 318 が watch_sent.json（送った印）と watch_ask_picks（答え）を読み、owner_decisions → GHA reflect へ。

  例（ラス隊長・週1回のまとめ。月曜 10:45 に送り、返事は毎日 9:00 と 18:00 に読む）:
    orca automations create --bot "300品質・タスク_ラス隊長" --name "318 答え待ちの週のまとめ" \
      --trigger "45 10 * * 1" --runs-in new \
      --precheck "python3 ~/git-repos/scripts/jarvis_todoist_318_watch_send.py check" \
      --prompt "python3 ~/git-repos/scripts/jarvis_todoist_318_watch_send.py replies と send を順に実行する。見送り・対象なしはログのみ（Slack報告不要）"
    orca automations create --bot "300品質・タスク_ラス隊長" --name "318 答え待ちの返事読み" \
      --trigger "0 9,18 * * *" --runs-in new \
      --precheck "python3 ~/git-repos/scripts/jarvis_todoist_318_watch_send.py check" \
      --prompt "python3 ~/git-repos/scripts/jarvis_todoist_318_watch_send.py replies を実行する。対象なしはログのみ（Slack報告不要）"

置き場（git 管理外）: .jarvis_state/todoist_318/watch_outbox.json（318 が書く）・watch_sent.json（ここが書く）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import jarvis_todoist_318_ask_once as ao  # noqa: E402
import jarvis_todoist_318_comment as cm  # noqa: E402
import jarvis_todoist_318_slot as sl  # noqa: E402
import jarvis_todoist_318_watch_ask as wa  # noqa: E402

JST = timezone(timedelta(hours=9))
DEFAULT_STATE = HERE.parent / ".jarvis_state"


REPLIES_CHECKED_NAME = "replies_checked.json"  # 返事を最後に読みに行った時刻（cmd_replies が書く）


def _now() -> datetime:
    return datetime.now(JST)


def _load(state_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    root = state_dir / "todoist_318"
    outbox = wa.read_json(root / wa.OUTBOX_NAME, {"items": []})
    sent = wa.read_json(root / wa.SENT_NAME, {})
    return outbox, sent


def unsent(outbox: dict[str, Any], sent: dict[str, Any], now: datetime, within_hours: int) -> list[dict[str, Any]]:
    out = []
    for it in outbox.get("items") or []:
        if it.get("kind") == "digest":  # 週1回のまとめ: 1通。どれか1問でも送った印があれば送り済み
            asks = it.get("asks") or []
            if not it.get("digest_id") or not asks or it.get("digest_sent") or any(str(a.get("ask_id")) in sent for a in asks):
                continue
        else:
            aid = str(it.get("ask_id") or "")
            if not aid or aid in sent or it.get("skipped_out_of_slot") or it.get("skipped_ask"):
                continue
        try:
            at = datetime.fromisoformat(str(it.get("created_at")))
        except ValueError:
            continue
        if now - at < timedelta(hours=within_hours):  # 古い物は 318 が次の朝に戻して選び直す
            out.append(it)
    return out


def orca_post_text(to: str, text: str) -> tuple[int, str]:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", prefix="slack-notice-", delete=False, encoding="utf-8") as f:
        f.write(text)
        path = f.name
    try:
        r = subprocess.run(["orca", "slack", "post", to, "--text-file", path], capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(path)
    if r.returncode != 0:
        return r.returncode, (r.stderr or "").strip()[:200]
    return 0, post_ref(r.stdout or "")


def send_notice(state_dir: Path, *, post_text: Callable[[str, str], tuple[int, str]], now: datetime, dry: bool) -> int:
    """枠の外の締切・繰り返しの知らせ（318 が置いた今日の控えを1日1通）。"""
    root = state_dir / "todoist_318"
    try:
        doc = sl.pending_notice(root, now.date())
    except Exception as e:  # noqa: BLE001
        print(f"枠の外の知らせの控えが読めません（{type(e).__name__}）", file=sys.stderr)
        return 1
    if not doc:
        return 0
    if dry:
        print("下見: 枠の外の知らせ 1通")
        return 0
    rc, ref = post_text(str(doc["to"]), str(doc["text"]))
    if rc != 0:
        print(f"枠の外の知らせを送れませんでした（{ref}）。次の回にまた送る", file=sys.stderr)
        return 1
    sl.mark_notice_sent(root, doc, now.date())
    print("318 枠の外の知らせ 送った 1通")
    return 0


def orca_post(to: str, card: dict[str, Any]) -> tuple[int, str]:
    with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="slack-card-", delete=False, encoding="utf-8") as f:
        json.dump(card, f, ensure_ascii=False)
        path = f.name
    try:
        r = subprocess.run(["orca", "slack", "post", to, "--card-file", path], capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(path)
    if r.returncode != 0:
        return r.returncode, (r.stderr or "").strip()[:200]
    return 0, post_ref(r.stdout or "")


REF_RE = re.compile(r"slack:[A-Z0-9]+:[A-Z0-9]+(?::[0-9A-Za-z._-]*)*")


def post_ref(stdout: str) -> str:
    """orca slack post の出力から投稿の ref（slack:T…:D…::ts）を取る。後ろの説明の文は ref ではない。無ければ空。"""
    for line in stdout.splitlines():
        m = REF_RE.search(line)
        if m:
            return m.group(0)
    return ""


QUEUED_MARK = "::post-"  # orca slack post がすぐ返す仮の ref（送った回のチャットの中でしか使えない）
_MSG_REF_RE = re.compile(r"^(slack:[A-Z0-9]+:[A-Z0-9]+::\d+\.\d+)\s+https?://")


def channel_messages(read_out: str) -> list[tuple[str, str]]:
    """`orca slack read <DM>` の文から（投稿の ref, 本文）を並べる。ref は ts の形（slack:T…:D…::<ts>）だけ。"""
    out: list[tuple[str, str]] = []
    ref, buf, inside = "", [], False
    for line in read_out.splitlines():
        if inside:
            if line.strip() == ">>>":
                inside = False
                if ref:
                    out.append((ref, "\n".join(buf)))
                ref = ""
            else:
                buf.append(line)
            continue
        m = _MSG_REF_RE.match(line.strip())
        if m:
            ref = m.group(1)
        elif line.strip() == "<<<":
            inside, buf = True, []
    return out


def orca_read_place(ref: str) -> tuple[int, str]:
    r = subprocess.run(["orca", "slack", "read", ref, "--limit", "100"], capture_output=True, text=True, timeout=60)
    return r.returncode, (r.stdout if r.returncode == 0 else (r.stderr or "").strip()[:200])


def resolve_refs(sent: dict[str, Any], read_place: Callable[[str], tuple[int, str]] = orca_read_place) -> int:
    """仮の ref（…::post-<uuid>）を、DM の一覧で問いID が載った投稿の本当の ref（…::<ts>）に置き換える。
    別の回（別チャット）の replies でも読めるようにするため。置き換えた数を返す（読めない時は 0・そのまま残す）。"""
    queued = {aid: m for aid, m in sent.items() if QUEUED_MARK in str((m or {}).get("ref") or "")}
    n = 0
    for place in sorted({str(m["ref"]).split("::", 1)[0] for m in queued.values()}):
        rc, text = read_place(place)
        if rc != 0:
            print(f"DM の一覧が読めませんでした（{text}）", file=sys.stderr)
            continue
        for ref, body in channel_messages(text):
            for aid, m in queued.items():
                if str(m.get("digest") or aid) in body and QUEUED_MARK in str(m.get("ref") or "") and str(m["ref"]).startswith(place + "::"):
                    m["ref_queued"], m["ref"] = m["ref"], ref
                    n += 1
    return n


def reply_card(card: dict[str, Any]) -> dict[str, Any]:
    """作成済みの未送信カードも番号返信にそろえる（問いIDは保つ）。"""
    blocks = []
    for block in card.get("blocks") or []:
        if block.get("type") == "links":
            continue
        block = dict(block)
        if block.get("type") == "text":
            block["text"] = str(block.get("text") or "").replace(
                "→ 番号か言葉で返信（音声でOK）。iPhone はボタンでも。",
                "→ 番号か言葉で返信（音声でOK）\n",
            )
        blocks.append(block)
    return {**card, "blocks": blocks}


def cmd_send(state_dir: Path, *, post: Callable[[str, dict[str, Any]], tuple[int, str]] = orca_post,
             now: datetime | None = None, dry: bool = False,
             read_place: Callable[[str], tuple[int, str]] = orca_read_place,
             sleep: Callable[[float], None] = time.sleep,
             eligible: Callable[[str], bool] | None = None,
             post_text: Callable[[str, str], tuple[int, str]] | None = None,
             comments: Callable[[str], list[dict[str, Any]]] | None = None,
             comment: Callable[[str, str], Any] | None = None,
             lookup: Callable[..., dict[str, Any]] | None = None) -> int:
    now = now or _now()
    eligible, post_text = eligible or sl.task_eligible, post_text or orca_post_text
    token = (os.environ.get("TODOIST_API_TOKEN_OWNER") or "").strip()
    comments = comments or (lambda tid: ao.read_comments(token, tid))
    comment = comment or cm.TodoistCommentWriter(token).post_comment
    lookup = lookup or ao.ask_ledger_lookup
    notice_rc = send_notice(state_dir, post_text=post_text, now=now, dry=dry)  # DM の見送り・停止に関係なく送る
    rc = _send_asks(state_dir, post=post, now=now, dry=dry, read_place=read_place, sleep=sleep, eligible=eligible,
                    comments=comments, comment=comment, lookup=lookup, post_text=post_text)
    return rc or notice_rc


def _write_outbox(state_dir: Path, outbox: dict[str, Any]) -> None:
    path = state_dir / "todoist_318" / wa.OUTBOX_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(outbox, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _send_asks(state_dir: Path, *, post: Callable[[str, dict[str, Any]], tuple[int, str]], now: datetime, dry: bool,
               read_place: Callable[[str], tuple[int, str]], sleep: Callable[[float], None],
               eligible: Callable[[str], bool], comments: Callable[[str], list[dict[str, Any]]],
               comment: Callable[[str, str], Any], lookup: Callable[..., dict[str, Any]],
               post_text: Callable[[str, str], tuple[int, str]] = orca_post_text) -> int:
    cfg = wa.load_config()
    outbox, sent = _load(state_dir)
    if not cfg["enabled"]:
        print("318 DMは停止中")
        return 0
    pending = pending_count(state_dir, sent, now, cfg)
    if pending > cfg["max_pending"] or outbox.get("paused_on") == now.date().isoformat():
        if not dry and outbox.get("paused_on") != now.date().isoformat():
            outbox["paused_on"] = now.date().isoformat()
            _write_outbox(state_dir, outbox)
        print(f"318 DM見送り: 返事待ち{pending}件（上限{cfg['max_pending']}件）")
        return 0
    todo = unsent(outbox, sent, now, cfg["send_within_hours"])
    if not todo:
        print("送る問いはありません")
        return 0
    try:
        ask_cfg = sl.load_slot()["ask_once"]
    except sl.SlotConfigError as e:
        print(f"{e}。送りません", file=sys.stderr)
        return 1
    n = skipped = declined = 0
    not_asked: dict[str, int] = {}
    failed = False

    def held(it: dict[str, Any], why: str) -> None:  # 今は送らない。次の回にまた確かめる
        nonlocal failed
        failed = True
        not_asked[why] = not_asked.get(why, 0) + 1
        it["send_blocked"] = why
        _write_outbox(state_dir, outbox)

    def check(entry: dict[str, Any], label: str) -> str:
        """送る前の確かめ（1問ずつ）。ok／skip（枠の外）／declined／held／stop を返す。印は entry に付ける。"""
        nonlocal failed
        tid = str(entry.get("task_id") or "")
        try:
            ok = eligible(tid)
        except Exception as e:  # noqa: BLE001
            print(f"Todoist で枠の中か確かめられません（{label}・{type(e).__name__}）。送りません", file=sys.stderr)
            failed = True
            return "stop"
        if not ok:  # 作った後に枠を出た（完了した）問いは送らない。翌朝の 318 が戻し、枠に入ったらまた聞く
            entry["skipped_out_of_slot"] = now.isoformat(timespec="seconds")
            _write_outbox(state_dir, outbox)
            return "skip"
        v = ao.gate(tid, read=comments, now=now, cfg=ask_cfg, lookup=lookup)
        if v["ledger"] in ("no_key", "unreadable"):
            entry["ledger_note"] = v["ledger"]
        if v["why"] == "unreadable":
            print(f"コメントが読めません（{label}）。次の回にまた確かめます", file=sys.stderr)
            held(entry, "unreadable")
            return "held"
        if not v["ask"]:  # ほかの担当が聞く・台帳が待つ／前の答え。翌朝の 318 が戻して確かめ直す
            entry["skipped_ask"] = {"why": v["why"], "at": now.isoformat(timespec="seconds")}
            entry.pop("send_blocked", None)
            _write_outbox(state_dir, outbox)
            not_asked[v["why"]] = not_asked.get(v["why"], 0) + 1
            return "declined"
        if not v["own_plan"]:  # 先に自分の【質問予定】を書く。送り直しの回はもう書いてあるので重ねない
            try:
                comment(tid, ao.plan_comment(str(entry["ask_id"]), now))
            except Exception as e:  # noqa: BLE001
                print(f"質問予定を書けません（{label}・{type(e).__name__}）。送りません", file=sys.stderr)
                held(entry, "plan_write")
                return "held"
        if entry.pop("send_blocked", None):
            _write_outbox(state_dir, outbox)
        return "ok"

    total = 0
    for it in todo:
        if it.get("kind") == "digest":
            asks = [a for a in it["asks"] if not a.get("skipped_out_of_slot") and not a.get("skipped_ask")]
            total += len(asks)
            if dry:
                for a in asks:
                    v = ao.gate(str(a.get("task_id") or ""), read=comments, now=now, cfg=ask_cfg, lookup=None)
                    print(f"下見: まとめ{a['num']} {a['line']}" + ("" if v["ask"] else f"（聞かない: {ao.WHY[v['why']]}）"))
                continue
            keep, stop = [], False
            for a in asks:
                r = check(a, f"まとめ{a['num']}")
                if r == "stop":
                    stop = True
                    break
                skipped += r == "skip"
                declined += r == "declined"
                if r == "ok":
                    keep.append(a)
            if stop:
                break
            if not keep:
                continue
            text = wa.digest_text(cfg, [str(a["line"]) for a in keep], str(it["digest_id"]))  # 外した問いを詰めて番号を振り直す
            rc, ref = post_text(str(it.get("to") or cfg["weekly"]["to"]), text)
            if rc != 0:
                print(f"まとめを送れませんでした（{ref}）。次の回にまた送る", file=sys.stderr)
                failed = True
                break
            for num, a in enumerate(keep, 1):
                sent[str(a["ask_id"])] = {"sent_at": now.isoformat(timespec="seconds"), "ref": ref, "task_label": f"まとめ{num}",
                                          "digest": str(it["digest_id"]), "num": num}
            it["digest_sent"] = now.isoformat(timespec="seconds")
            wa_write(state_dir, sent)
            _write_outbox(state_dir, outbox)
            n += len(keep)
            continue
        total += 1
        if dry:
            tid = str(it.get("task_id") or "")
            v = ao.gate(tid, read=comments, now=now, cfg=ask_cfg, lookup=None)  # 読むだけ。台帳は引かない（照会の記録が残るため）
            print(f"下見: {it['label']} {it['card']['title']}" + ("" if v["ask"] else f"（聞かない: {ao.WHY[v['why']]}）"))
            continue
        r = check(it, str(it["label"]))
        if r == "stop":
            break
        skipped += r == "skip"
        declined += r == "declined"
        if r != "ok":
            continue
        card = reply_card(it["card"])
        rc, ref = post(str(it.get("to") or f"user:{cfg['dm_user']}"), card)
        if rc != 0:
            print(f"送れませんでした（{it['label']}・{ref}）。残りも止めます（次の回にまた送る）", file=sys.stderr)
            break
        sent[str(it["ask_id"])] = {"sent_at": now.isoformat(timespec="seconds"), "ref": ref, "task_label": it["label"]}
        wa_write(state_dir, sent)  # 1通ごとに印（途中で止まっても二重に送らない）
        n += 1
    # 送った直後の ref は仮（post-…）。Slack が送り終えるのを少し待ち、DM の一覧から本当の ts の ref にして残す
    for i in range(3):
        if not any(QUEUED_MARK in str((m or {}).get("ref") or "") for m in sent.values()):
            break
        sleep(3 * (i + 1))
        if resolve_refs(sent, read_place):
            wa_write(state_dir, sent)
    left = sum(QUEUED_MARK in str((m or {}).get("ref") or "") for m in sent.values())
    print(f"318 答え待ち 送った {n}／{total}件" + (f"（枠の外で送らない {skipped}件）" if skipped else "")
          + (("（聞かなかった " + "・".join(f"{ao.WHY[k]}{v}件" for k, v in not_asked.items()) + "）") if not_asked else "")
          + (f"（ref が仮のまま {left}件・次の replies で直す）" if left else ""))
    return 0 if dry or (not failed and n + skipped + declined == total) else 1


def wa_write(state_dir: Path, sent: dict[str, Any]) -> None:
    path = state_dir / "todoist_318" / wa.SENT_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    # 週次へ回した後の番号返信にも使うため、問いIDと投稿参照は保持する。
    tmp.write_text(json.dumps(sent, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def unanswered(state_dir: Path, sent: dict[str, Any]) -> dict[str, Any]:
    """送った印と翌朝の取込履歴を突き合わせる（queued は送信済みの印がある分だけ）。"""
    hist = wa.read_json(state_dir / "todoist_318" / "history.json", {"tasks": {}})
    by_ask = {str((r.get("watch_ask") or {}).get("ask_id")): r for r in hist.get("tasks", {}).values()
              if (r.get("watch_ask") or {}).get("ask_id")}
    superseded = {str(q.get("ask_id")) for r in hist.get("tasks", {}).values() for q in r.get("watch_reasked", [])}
    out = {}
    for aid, mark in sent.items():
        if aid in superseded:
            continue
        row = by_ask.get(aid) or {}
        q = row.get("watch_ask") or {}
        if mark.get("reply") or q.get("state") in ("answered", "free"):
            continue
        if row.get("queue_state") and row["queue_state"] != "pending":
            continue
        out[aid] = mark
    return out


def pending_count(state_dir: Path, sent: dict[str, Any], now: datetime, cfg: dict[str, Any]) -> int:
    hist = wa.read_json(state_dir / "todoist_318" / "history.json", {"tasks": {}})
    weekly = {str((r.get("watch_ask") or {}).get("ask_id")) for r in hist.get("tasks", {}).values()
              if (r.get("watch_ask") or {}).get("state") == "weekly"}
    return len(set(unanswered(state_dir, sent)) - weekly)


def insert_pick(row: dict[str, Any], env: dict[str, str] | None = None, opener: Any = None) -> str:
    """watch_ask_picks に1行（主キー ask_id。もうあれば最初の答えのまま）。"""
    import urllib.error  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415

    import watch_ask_lib as lib  # noqa: PLC0415

    p = lib.Picks(env, opener)
    try:
        p._req("POST", "", row)  # noqa: SLF001
    except urllib.error.HTTPError as e:
        if e.code == 409:
            return "already"
        raise
    return "ok"


_MSG_RE = re.compile(r"^\[Orca: (.+?) (wrote|posted), [^\]]*\]$")


def owner_replies(read_out: str) -> list[str]:
    """`orca slack read <ref>` の文から人の返事（ボット・アプリの投稿を除く）を古い順に。"""
    out, who, buf, inside = [], "", [], False
    for line in read_out.splitlines():
        if not inside:
            m = _MSG_RE.match(line.strip())
            if m:
                who = "" if (m.group(2) == "posted" or "(bot)" in m.group(1)) else m.group(1)
            elif line.strip() == "<<<":
                inside, buf = True, []
            continue
        if line.strip() == ">>>":
            inside = False
            if who:
                out.append("\n".join(buf).strip())
            who = ""
            continue
        buf.append(line)
    return [t for t in out if t]


def orca_read(ref: str) -> tuple[int, str]:
    r = subprocess.run(["orca", "slack", "read", ref, "--limit", "20"], capture_output=True, text=True, timeout=60)
    return r.returncode, (r.stdout if r.returncode == 0 else (r.stderr or "").strip()[:200])


def replies_due(state_dir: Path, now: datetime, min_hours: int) -> bool:
    """前に返事を読みに行ってから min_hours 以上たったか。印が無い・読めない時は読みに行く。"""
    mark = wa.read_json(state_dir / "todoist_318" / REPLIES_CHECKED_NAME, {})
    try:
        return now - datetime.fromisoformat(str(mark.get("at"))) >= timedelta(hours=min_hours)
    except (AttributeError, TypeError, ValueError):
        return True


def mark_replies_checked(state_dir: Path, now: datetime) -> None:
    p = state_dir / "todoist_318" / REPLIES_CHECKED_NAME
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"at": now.isoformat(timespec="seconds")}) + "\n", encoding="utf-8")


def cmd_replies(state_dir: Path, *, read: Callable[[str], tuple[int, str]] = orca_read,
                insert: Callable[[dict[str, Any]], str] | None = None, now: datetime | None = None,
                read_place: Callable[[str], tuple[int, str]] = orca_read_place) -> int:
    """送った問いのスレッドの返事を読み、番号が分かった物を watch_ask_picks へ（最初の答えだけ）。"""
    now = now or _now()
    cfg = wa.load_config()
    _, sent = _load(state_dir)
    if resolve_refs(sent, read_place):  # 仮の ref は別の回では読めない（That ref names no post of this bot's.）
        wa_write(state_dir, sent)
    if insert is None:
        insert = insert_pick
    got = free = 0
    open_marks = unanswered(state_dir, sent)
    digests: dict[str, dict[int, str]] = {}  # まとめの ref → {番号: 問いID}（答えた物も入れる。番号の数で1問だけか分かる）
    for aid, mark in sent.items():
        if isinstance(mark, dict) and mark.get("digest") and str(mark.get("ref") or "").startswith("slack:"):
            digests.setdefault(str(mark["ref"]), {})[int(mark.get("num") or 0)] = aid
    for ref, by_num in digests.items():
        if not any(a in open_marks and not (sent[a] or {}).get("reply") for a in by_num.values()):
            continue
        rc, text = read(ref)
        if rc != 0:
            print(f"読めませんでした（まとめ・{text}）", file=sys.stderr)
            continue
        for body in owner_replies(text):
            picks = wa.parse_digest_reply(body, cfg, sorted(by_num))
            if not picks:
                free += bool(body.strip())
                continue
            for num, no in picks.items():
                aid = by_num[num]
                mark = sent[aid]
                if aid not in open_marks or mark.get("reply"):
                    continue  # 最初の答えだけ
                o = wa.option_of(cfg, no)
                res = insert({"ask_id": aid, "bot": cfg["bot_code"], "item": str(cfg["item_no"]), "choice": o["no"],
                              "choice_label": o["label"], "picked_at": now.isoformat(timespec="seconds")})
                mark["reply"] = {"no": o["no"], "at": now.isoformat(timespec="seconds"), "result": res}
                wa_write(state_dir, sent)
                got += 1
    for aid, mark in open_marks.items():
        ref = str((mark or {}).get("ref") or "")
        if not ref.startswith("slack:") or (mark or {}).get("reply") or (mark or {}).get("digest"):
            continue
        rc, text = read(ref)
        if rc != 0:
            print(f"読めませんでした（{mark.get('task_label')}・{text}）", file=sys.stderr)
            continue
        words = ""
        for body in owner_replies(text):
            p = wa.parse_reply(body, cfg, [])
            o = wa.option_of(cfg, p["no"])
            if o is None:
                if p["free"]:
                    free += 1
                    words = body
                continue
            res = insert({"ask_id": aid, "bot": cfg["bot_code"], "item": str(cfg["item_no"]), "choice": o["no"],
                          "choice_label": o["label"], "picked_at": now.isoformat(timespec="seconds")})
            mark["reply"] = {"no": o["no"], "at": now.isoformat(timespec="seconds"), "result": res}
            wa_write(state_dir, sent)
            got += 1
            break
        else:  # 番号の答えが無い。言葉は翌朝の 318 がタスクに「【本人回答】」で残す（後から番号が来ればそちらが先）
            text200 = wa.redact(words, 200)
            if words and (mark.get("words") or {}).get("text") != text200:
                mark["words"] = {"text": text200, "at": now.isoformat(timespec="seconds")}
                wa_write(state_dir, sent)
    mark_replies_checked(state_dir, now)
    print(f"318 答え待ち 返事の取り込み {got}件" + (f"（番号にならない言葉の返事 {free}件・1件ずつの問いは翌朝の318がタスクに残す。まとめは番号で答え直しを待つ）" if free else ""))
    return 0


def cmd_answer(ask_id: str, choice: int, *, insert: Callable[[dict[str, Any]], str] = insert_pick) -> int:
    cfg = wa.load_config()
    o = wa.option_of(cfg, choice)
    if o is None:
        print(f"選択肢は 1〜{len(cfg['options'])}", file=sys.stderr)
        return 2
    if not wa.ASK_ID_RE.match(ask_id):
        print("問いID の形が違う（wa-＋16桁）", file=sys.stderr)
        return 2
    res = insert({"ask_id": ask_id, "bot": cfg["bot_code"], "item": str(cfg["item_no"]), "choice": choice,
                  "choice_label": o["label"], "picked_at": _now().isoformat(timespec="seconds")})
    print(f"受けました：{o['no']} {o['label']}" if res == "ok" else "もう答えを受けています（最初の答えのまま）")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--state-dir", default=str(DEFAULT_STATE))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    s = sub.add_parser("send")
    s.add_argument("--dry-run", action="store_true")
    sub.add_parser("replies")
    a = sub.add_parser("answer")
    a.add_argument("--ask-id", required=True)
    a.add_argument("--choice", type=int, required=True)
    args = ap.parse_args(argv)
    state_dir = Path(args.state_dir).expanduser()
    if args.cmd == "check":
        try:
            if sl.pending_notice(state_dir / "todoist_318", _now().date()):
                print("送る知らせ 1 通（枠の外の締切・繰り返し）")
                return 0
        except Exception as e:  # noqa: BLE001
            print(f"知らせの控えが読めない（{type(e).__name__}）", file=sys.stderr)
        try:
            cfg = wa.load_config()
            outbox, sent = _load(state_dir)
        except Exception as e:  # noqa: BLE001
            print(f"読めない（{type(e).__name__}）", file=sys.stderr)
            return 2
        now = _now()
        pending = pending_count(state_dir, sent, now, cfg)
        n = len(unsent(outbox, sent, now, cfg["send_within_hours"])) if cfg["enabled"] else 0
        if pending > cfg["max_pending"] or outbox.get("paused_on") == now.date().isoformat():
            n = 0
        replies = sum(str(m.get("ref") or "").startswith("slack:") for m in unanswered(state_dir, sent).values())
        if pending > cfg["max_pending"] or outbox.get("paused_on") == now.date().isoformat():
            print(f"318 DM見送り: 返事待ち{pending}件（上限{cfg['max_pending']}件）／返事確認 {replies}件")
        else:
            print(f"送る問い {n} 件／返事確認 {replies}件")
        if replies and not replies_due(state_dir, now, cfg["reply_check_min_hours"]):
            print(f"返事は {cfg['reply_check_min_hours']} 時間以内に確認済み")
            replies = 0
        return 0 if cfg["enabled"] and (n or replies) else 1
    import watch_ask_lib as lib  # noqa: PLC0415

    if args.cmd == "send":
        lib.load_private_env()  # 送る直前に Todoist で枠の中かを読む
        return cmd_send(state_dir, dry=args.dry_run)
    lib.load_private_env()
    if args.cmd == "replies":
        return cmd_replies(state_dir)
    return cmd_answer(args.ask_id, args.choice)


if __name__ == "__main__":
    raise SystemExit(main())
