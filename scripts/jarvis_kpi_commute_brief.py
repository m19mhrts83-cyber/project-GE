#!/usr/bin/env python3
"""KPI「通勤ブリーフ：話した件数÷載せた件数」（/kpi・アイテム589）: Slack に残っている記録から日ごとに数える。

読むだけ（Slack の conversations.history／replies と判断ログの select だけ。投稿・AI 呼び出しはしない）。
朝の Mac 更新（jarvis_morning_mac_refresh.py）で毎日1回。毎回さかのぼって数え直すので、その日の通話の分は次の朝に入る。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_commute_brief.py          # 表示だけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kpi_commute_brief.py --push   # metrics kpi_commute_brief と sync_meta kpi_commute_brief へ

数え方:
  載せた … ブリーフ本文のメールと判断待ちの番号つきの項目＋「続き」。ニュース・報告だけ・「着いたら見る」は数えない
  話した … (1) ジュゲムのまとめに「話した件数 N」の数字があればそれ（how=stated）
           (2) 数字は無いが通話後のまとめがあれば、載せた項目のうち、まとめ（同じ日の返信）か判断ログ
               commute_voice に出てくる物（how=matched・推定。アイテム番号・デスクの id・件名の語で突き合わせる）
           (3) まとめが無い日は null（how=none）。話さなかったのか書かれなかったのか分からないので 0 にしない
公開リポなので、本文・件名・相手の名前は読んでも保存しない（数だけ）。読めない時は error に理由を書き、前の値を残す。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

JST = timezone(timedelta(hours=9))
METRIC = "kpi_commute_brief"
ENTITY = "ai_hub"
DAYS = 30
# ブリーフの直後の返信は「受け取りました」（通話の前）なので、まとめとして読まない
ACK_SEC = 10 * 60

Getter = Callable[[str, dict[str, Any]], dict[str, Any]]

HEADING = re.compile(r"^\s*(?:■|【|――)")
COUNTED = re.compile(r"第[12]部|メール|判断|期限もの")
NOT_COUNTED = re.compile(r"聞き方|進め方|決まり|ニュース|報告だけ|改善|通話の?(?:後|あと)|まとめ|着いたら見る|読み上げここまで")
NUMBERED = re.compile(r"(?:^|(?<=[\s。）)]))(\d{1,2})(?:\.\s|件目。)", re.M)
MORE = re.compile(r"続き(?:が要る時の残り)?は[、]?(.+)")
SUMMARY = re.compile(r"まとめ|聞き取り結果|ブリーフ結果|通話は終了")
STATED = re.compile(r"話した(?:判断事項|件数)?\s*[:：]?\s*(\d{1,2})\s*件?\s*[／/]\s*載せた")
NOT_SPOKEN = re.compile(r"未協議|話していない|触れていない|聞いていない")
NAME_RUN = re.compile(r"[一-龥々ァ-ヴーA-Za-z]{3,}")
# どの件にも出る言い回し。件名の手がかりにしない
GENERIC = {"未確認", "確認済", "見送り", "返信済", "送信済", "判断待", "未回答"}
DESK_ID = re.compile(r"\b(?:gha|re-vendor)-[0-9a-z-]*[0-9a-f]{8,}\b")


def slack_getter(token: str) -> Getter:
    def get(method: str, params: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            f"https://slack.com/api/{method}?{urllib.parse.urlencode(params)}", headers={"Authorization": f"Bearer {token}"}
        )
        for n in range(4):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    d = json.loads(r.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as e:
                if e.code != 429 or n == 3:
                    raise
                time.sleep(min(60, int(e.headers.get("Retry-After") or 30)))
        if not d.get("ok"):
            raise RuntimeError(f"slack {method}: {d.get('error')}")
        return d

    return get


def paged(get: Getter, method: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cur = ""
    for _ in range(50):
        d = get(method, {**params, "limit": 200, **({"cursor": cur} if cur else {})})
        out += d.get("messages") or []
        cur = (d.get("response_metadata") or {}).get("next_cursor") or ""
        if not cur:
            return out
    raise RuntimeError(f"slack {method}: 多すぎて読み切れない")


def jst(ts: str) -> datetime:
    return datetime.fromtimestamp(float(ts), JST)


def is_brief(text: str) -> bool:
    return "ジュゲムへ：通勤ブリーフ" in text[:120]


def _more_count(rest: str) -> int:
    """「続きは次の4件です」「続きが要る時の残りは、A、B、Cの件です」の件数。番号つきで並べた時は呼ばない。"""
    if re.match(r"(?:ありません|余裕)", rest):
        return 0
    m = re.search(r"(\d{1,2})\s*件", rest)
    if m:
        return int(m.group(1))
    flat = re.sub(r"（[^）]*）|「[^」]*」", "", rest).split("。")[0]
    return len([p for p in flat.split("、") if p.strip()])


def parse_brief(text: str) -> dict[str, Any]:
    """載せた項目（件名の一文だけ手元で使う）・続きの件数・アイテム番号・デスクの id。"""
    read_part, _, later = text.partition("着いたら見る（読み上げ対象外）")
    sections: list[str] = [""]
    titles: list[str] = [""]
    on = True  # 見出しの無い初期の型（全部が項目）
    for line in read_part.splitlines():
        if HEADING.match(line):
            if line.lstrip().startswith("――") and "読み上げ" not in line:
                continue  # 「――ここまでで5件――」は区切りの線で、見出しではない
            on = bool(COUNTED.search(line)) and not NOT_COUNTED.search(line)
            sections.append("")
            titles.append(line)
        elif on:
            sections[-1] += line + "\n"
    entries: list[str] = []
    decisions: list[int] = []  # 判断待ちの項目が entries の何番目か
    more = 0
    for title, s in zip(titles, sections):
        marks: list[re.Match[str]] = []
        for m in NUMBERED.finditer(s):
            if int(m.group(1)) == len(marks) + 1:  # 1, 2, 3… と続く番号だけ（日付などを数えない）
                marks.append(m)
        if not marks:
            continue
        ends = [m.start() for m in marks[1:]] + [len(s)]
        if re.search(r"第2部|判断待ち", title):
            decisions += range(len(entries), len(entries) + len(marks))
        entries += [s[m.end():e] for m, e in zip(marks, ends)]
        # 続きが番号つきなら上で数え済み。最後の番号より後ろの文だけを見る
        rest = MORE.search(s, marks[-1].end())
        more += _more_count(rest.group(1)) if rest else 0
    item_line = re.search(r"^[・\s]*アイテム\s*[:：]?(.*\d{3}.*)$", later, re.M)
    ids = re.sub(r"（(?!残り)[^）]*）", "", item_line.group(1)) if item_line else ""
    items = list(dict.fromkeys(re.findall(r"(?<!\d)\d{3,4}(?!\d)", ids)))
    return {"entries": entries, "loaded": len(entries) + more, "items": items,
            "decisions": decisions, "desk_ids": sorted(set(DESK_ID.findall(later)))}


def _names(entry: str) -> set[str]:
    head = "".join(re.split(r"[。\n]+", entry.strip())[:2])
    return {run[i:i + 3] for run in NAME_RUN.findall(head) for i in range(len(run) - 2)} - GENERIC


def match_spoken(brief: dict[str, Any], said: str, voice_ids: set[str]) -> int:
    """載せた項目のうち、まとめか判断ログに出てくる物の数（推定。言い換えられた件名は拾えないので少なめに出る）。
    件名の語は、そのブリーフの中で1項目にしか出ない語だけを使う（どの項目か決まらない語では数えない）。"""
    said = "\n".join(s for s in re.split(r"[\n。]", said) if not NOT_SPOKEN.search(s))
    entries: list[str] = brief["entries"]
    hit = {
        i for i, e in enumerate(entries)
        if any(g in said and not any(g in o for j, o in enumerate(entries) if j != i) for g in _names(e))
    }
    nums = set(re.findall(r"(?<![\d/:.,#])\d{3,4}(?![\d万円件年:/])", said)) | voice_ids
    dec, items = brief["decisions"], brief["items"]
    extra = 0
    if len(items) >= len(dec):  # 末尾のアイテム番号は、判断待ちの項目と同じ順（余りは「続き」の分）
        hit |= {i for i, n in zip(dec, items) if n in nums}
        extra = sum(1 for n in items[len(dec):] if n in nums)
    # デスクの id はどの項目の物か決まらない（1項目に複数の id が付く）ので、件名で当たった数との多い方を取る
    desk = sum(1 for d in brief["desk_ids"] if d in voice_ids or d in said)
    mails_hit = len(hit - set(dec))
    return min(brief["loaded"], len(hit) - mails_hit + max(mails_hit, desk) + extra)


def count_day(brief_msg: dict[str, Any], replies: list[dict[str, Any]], bot_user: str, voice_ids: set[str]) -> dict[str, Any]:
    at = jst(brief_msg["ts"])
    b = parse_brief(str(brief_msg.get("text") or ""))
    posts = [
        str(r.get("text") or "") for r in replies
        if r.get("user") == bot_user and float(r["ts"]) - float(brief_msg["ts"]) > ACK_SEC and jst(r["ts"]).date() == at.date()
    ]
    row: dict[str, Any] = {"day": at.date().isoformat(), "loaded": b["loaded"], "spoken": None, "how": "none"}
    stated = [int(m.group(1)) for p in posts for m in [STATED.search(p)] if m]
    if stated:
        row.update(spoken=min(stated[-1], b["loaded"]), how="stated")
    elif summaries := [p for p in posts if SUMMARY.search(p)]:
        n = match_spoken(b, "\n".join(summaries), voice_ids)
        if n:  # まとめはあるのに1つも突き合わない時は「話した 0件」と言い切れない
            row.update(spoken=n, how="matched")
    return row


def build(messages: list[dict[str, Any]], replies_of: Callable[[str], list[dict[str, Any]]], bot_user: str,
          voice: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids: dict[str, set[str]] = {}
    for v in voice:
        d = datetime.fromisoformat(re.sub(r"\.\d+", "", str(v["decided_at"])).replace("Z", "+00:00")).astimezone(JST).date().isoformat()
        ids.setdefault(d, set()).add(str(v.get("target_id") or ""))
    rows: dict[str, dict[str, Any]] = {}
    for m in sorted(messages, key=lambda x: float(x["ts"])):
        if not is_brief(str(m.get("text") or "")):
            continue
        day = jst(m["ts"]).date().isoformat()
        row = count_day(m, replies_of(m["ts"]) if m.get("reply_count") else [], bot_user, ids.get(day, set()))
        if row["loaded"]:
            rows[day] = row
    return [rows[d] for d in sorted(rows)]


def client() -> Any:
    from supabase import create_client

    return create_client(os.environ["JARVIS_SUPABASE_URL"].strip(), os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"].strip())


def jugemu_user(messages: list[dict[str, Any]]) -> str:
    """ブリーフの宛先（先頭のメンション）＝まとめを書く相手。id をコードに持たない。"""
    for m in sorted(messages, key=lambda x: -float(x["ts"])):
        t = str(m.get("text") or "")
        hit = re.match(r"\s*<@([A-Z0-9]+)", t) if is_brief(t) else None
        if hit:
            return hit.group(1)
    return ""


def collect(now: datetime) -> dict[str, Any]:
    rep: dict[str, Any] = {"generated_at": now.isoformat(timespec="seconds")}
    try:
        token = (os.environ.get("SLACK_BOT_TOKEN") or "").strip()
        channel = (os.environ.get("SLACK_CHANNEL_AI_HUB") or "").strip()
        if not token or not channel:
            raise RuntimeError("SLACK_BOT_TOKEN か SLACK_CHANNEL_AI_HUB が未設定")
        get = slack_getter(token)
        since = (now - timedelta(days=DAYS)).replace(hour=0, minute=0, second=0, microsecond=0)
        messages = paged(get, "conversations.history", {"channel": channel, "oldest": f"{since.timestamp():.0f}"})
        voice = (client().table("owner_decisions").select("decided_at,target_id").eq("surface", "commute_voice")
                 .gte("decided_at", since.isoformat()).limit(1000).execute().data or [])
        rows = build(messages, lambda ts: paged(get, "conversations.replies", {"channel": channel, "ts": ts})[1:],
                     jugemu_user(messages), voice)
        rep.update(ok=True, rows=rows)
    except Exception as e:
        rep.update(ok=False, error=f"{type(e).__name__}: {e}"[:200])
    return rep


def push(rep: dict[str, Any]) -> bool:
    try:
        sb = client()
        if rep.get("ok") and rep["rows"]:
            # value は載せた件数（空にできない列）。話した件数は分からない日があるので payload に null で持つ
            sb.table("metrics").upsert(
                [{"metric": METRIC, "entity": ENTITY, "value": r["loaded"], "unit": "件", "recorded_at": r["day"],
                  "payload": {**r, "counted_at": rep["generated_at"]}} for r in rep["rows"]],
                on_conflict="metric,entity,recorded_at",
            ).execute()
        meta = {"generated_at": rep["generated_at"], "ok": bool(rep.get("ok")), "error": rep.get("error")}
        sb.table("sync_meta").upsert(
            {"key": METRIC, "value": json.dumps(meta, ensure_ascii=False), "updated_at": rep["generated_at"]}, on_conflict="key"
        ).execute()
        return True
    except Exception as e:
        print(f"# supabase skip: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--push", action="store_true")
    args = ap.parse_args(argv)
    rep = collect(datetime.now(JST))
    if rep.get("ok"):
        for r in rep["rows"]:
            print(f"{r['day']} 載せた {r['loaded']} 話した {'—' if r['spoken'] is None else r['spoken']}（{r['how']}）")
    else:
        print(f"読めない: {rep.get('error')}")
    pushed = push(rep) if args.push else True
    if args.push:
        print(f"# push: {'ok' if pushed else '失敗'}", file=sys.stderr)
    return 0 if rep.get("ok") and pushed else 1


if __name__ == "__main__":
    raise SystemExit(main())
