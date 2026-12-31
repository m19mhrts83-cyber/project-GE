#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""714 議事録整理係 — 同じ会議のページが Notion に既にないかを、読むだけで確かめる（AI を呼ばない）。

控えの「保存済み」に無くても、手で作ったページがあると二重保存になる。置き場の直下と _Inbox の
ページ一覧、Notion 全体の検索から、同じ会議らしいページを探す。試運転（jarvis_minutes_714_trial.py）から使う。

手がかり:
  強い … 本文に会議ID／本文か題に同じ会議の題／題がよく似ている／Genspark の行に同じ作成時刻
  弱い … 題に会議と同じ日付（置き場の直下と _Inbox のページだけ。人が確かめる）
結果:
  suspected … 当たりあり（見送りの候補として人に出す。見送りは記録しない）
  none      … 当たりなし（見られる所をすべて読めた時だけ）
  unconfirmed … 読めない置き場や失敗があるので「無い」とは言えない。404 は「無い」ではない
読むのは GET と、検索・データベース照会の POST だけ。書き込みの口は持たない。
"""
from __future__ import annotations

import re
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any, Callable

import jarvis_meeting_minutes_curate as curate

JST = timezone(timedelta(hours=9))
MAX_LIST_PAGES = 20   # 1つの置き場で読む一覧の上限（100件ずつ）
MAX_BODY_READS = 25   # 1会議で本文を読むページの上限
SIMILAR = 0.6         # 題が「よく似ている」とする割合
MIN_TITLE = 8         # 本文に題があるかを見る時の、題の最短の文字数

Reader = Callable[[str, str, "dict[str, Any] | None"], "dict[str, Any]"]


class Unreadable(Exception):
    """Notion を読めなかった。reason は http_404 などの短い印（本文は持たない）。"""


def notion_reader(token: str, sleep: Callable[[float], None] = time.sleep) -> Reader:
    """読むだけの呼び口。GET と、/search・/databases/<id>/query の POST 以外は通さない。"""

    def read(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        query = method == "POST" and (path == "/search" or re.fullmatch(r"/databases/[^/?]+/query", path))
        if not (method == "GET" or query):
            raise ValueError(f"read only: {method}")
        if not token:
            raise Unreadable("no_token")
        for attempt in (1, 2, 3):
            try:
                return curate._notion_req(method, path, body, token)
            except SystemExit as e:
                m = re.match(r"Notion HTTP (\d+)", str(e))
                code = m.group(1) if m else "error"
                if code == "429" and attempt < 3:
                    sleep(2 * attempt)
                    continue
                raise Unreadable(f"http_{code}") from None
            except (OSError, ValueError) as e:  # 通信の失敗・壊れた応答
                raise Unreadable(type(e).__name__) from None
        raise Unreadable("http_429")

    return read


def _norm(text: str) -> str:
    """題を比べる形にする（[SB] などの札・日付・空白・記号を落とす）。"""
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = re.sub(r"\[[^\]]*\]", "", t)
    t = re.sub(r"20\d\d\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}\s*日?", "", t)
    return "".join(ch for ch in t if unicodedata.category(ch)[0] in "LN")


def dates_in(text: str) -> set[date]:
    t = unicodedata.normalize("NFKC", text or "")
    found = set()
    pat = r"(?<!\d)(20\d\d)(?:\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})|(\d\d)(\d\d)(?!\d))"
    for y, m1, d1, m2, d2 in re.findall(pat, t):
        try:
            found.add(date(int(y), int(m1 or m2), int(d1 or d2)))
        except ValueError:
            pass
    return found


def meeting_times(created: str) -> tuple[date | None, list[str]]:
    """控えの作成時刻（時差の印が無ければ UTC）から、日本の日付と時刻の書き方（JST・UTC）を作る。"""
    raw = str(created or "").replace("Z", "+00:00")
    raw = re.sub(r"(:\d\d)\.\d+", r"\1", raw)  # 秒の小数は使わない（古い Python は桁数で読めない）
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None, []
    if len(raw) <= 10:
        return dt.date(), []
    dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    jst = dt.astimezone(JST)
    return jst.date(), [f"{jst:%H:%M}", f"{dt.astimezone(timezone.utc):%H:%M}"]


def _plain(rich: list[dict[str, Any]] | None) -> str:
    return "".join(str(x.get("plain_text") or "") for x in rich or [])


def _page_url(page_id: str) -> str:
    return "https://app.notion.com/p/" + page_id.replace("-", "")


def _from_object(obj: dict[str, Any]) -> dict[str, Any]:
    """検索・データベース照会の1件（page）。"""
    title = next((_plain(v.get("title")) for v in (obj.get("properties") or {}).values()
                  if v.get("type") == "title"), "")
    pid = str(obj.get("id") or "")
    return {"id": pid, "title": title, "url": obj.get("url") or _page_url(pid),
            "created": str(obj.get("created_time") or "")}


def _paged(reader: Reader, method: str, path: str, body: dict[str, Any] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor = None
    for _ in range(MAX_LIST_PAGES):
        if method == "GET":
            data = reader("GET", path + (f"&start_cursor={cursor}" if cursor else ""), None)
        else:
            data = reader(method, path, {**(body or {}), **({"start_cursor": cursor} if cursor else {})})
        rows += data.get("results") or []
        if not data.get("has_more"):
            return rows
        cursor = data.get("next_cursor")
        if not cursor:
            break
    raise Unreadable("too_many_to_list")


def list_place(reader: Reader, place: dict[str, Any]) -> list[dict[str, Any]]:
    """置き場の直下のページ。読めなければ Unreadable（空の一覧にしない）。"""
    pid = str(place.get("page_id") or "")
    if not pid:
        raise Unreadable("no_page_id")
    if place.get("parent_type") == "database":
        rows = _paged(reader, "POST", f"/databases/{pid}/query", {"page_size": 100})
        return [_from_object(r) for r in rows]
    rows = _paged(reader, "GET", f"/blocks/{pid}/children?page_size=100", None)
    return [{"id": str(b.get("id") or ""), "title": str((b.get("child_page") or {}).get("title") or ""),
             "url": _page_url(str(b.get("id") or "")), "created": str(b.get("created_time") or "")}
            for b in rows if b.get("type") == "child_page"]


def read_places(reader: Reader, places: list[dict[str, Any]], inbox: dict[str, Any]) -> dict[str, Any]:
    """置き場（番号は一覧の順・1〜）と _Inbox の直下を1回だけ読む。"""
    pages: list[dict[str, Any]] = []
    unreadable: list[dict[str, Any]] = []
    for no, place in enumerate(places, 1):
        try:
            pages += list_place(reader, place)
        except Unreadable as e:
            unreadable.append({"no": no, "key": place.get("key"), "reason": str(e)})
    inbox_error = None
    try:
        pages += list_place(reader, inbox)
    except Unreadable as e:
        inbox_error = str(e)
    return {"total": len(places), "unreadable": unreadable, "inbox_error": inbox_error, "pages": pages}


def _body_text(reader: Reader, page_id: str) -> str:
    """ページの先頭100ブロックの文字（引用・囲みは1段下まで）。"""
    lines: list[str] = []
    nested = 0

    def take(blocks: list[dict[str, Any]], depth: int) -> None:
        nonlocal nested
        for b in blocks:
            kind = str(b.get("type") or "")
            lines.append(_plain((b.get(kind) or {}).get("rich_text")))
            if depth == 0 and b.get("has_children") and kind in ("quote", "callout") and nested < 3:
                nested += 1
                take(reader("GET", f"/blocks/{b['id']}/children?page_size=100", None).get("results") or [], 1)

    take(reader("GET", f"/blocks/{page_id}/children?page_size=100", None).get("results") or [], 0)
    return "\n".join(x for x in lines if x)


def find_duplicates(reader: Reader, meeting: dict[str, Any], index: dict[str, Any],
                    *, places_status: str, cache: dict[str, str | None] | None = None) -> dict[str, Any]:
    """1会議ぶんの確かめ。index は read_places の戻り。何も書かない。"""
    cache = {} if cache is None else cache
    mid = str(meeting.get("meeting_id") or "")
    title = str(meeting.get("title") or "")
    day, clocks = meeting_times(str(meeting.get("created") or ""))
    key = _norm(title)
    gaps: list[str] = []
    if places_status != "present":
        gaps.append(f"places_config_{places_status}")
    if index["unreadable"]:
        gaps.append("unreadable_places")
    if index["inbox_error"]:
        gaps.append("unreadable_inbox")
    if day is None:
        gaps.append("no_meeting_date")

    cands: dict[str, dict[str, Any]] = {p["id"]: {**p, "in_place": True} for p in index["pages"]}
    queries = [title[:100]] if key else []
    if day:
        queries += [f"{day.year}年{day.month}月{day.day}日", day.isoformat()]
    for q in queries:
        try:  # 関連順の1ページ分だけ。連携に付いていないページは出ない
            data = reader("POST", "/search", {"query": q, "page_size": 20,
                                              "filter": {"property": "object", "value": "page"}})
        except Unreadable:
            gaps.append("search_failed")
            break
        for obj in data.get("results") or []:
            p = _from_object(obj)
            cands.setdefault(p["id"], {**p, "in_place": False})

    ranked = []
    for p in cands.values():
        if curate.FAMILY_RE.search(p["title"]):
            continue
        other = _norm(p["title"])
        ratio = SequenceMatcher(None, key, other).ratio() if key and other else 0.0
        same_day = bool(day and day in dates_in(p["title"]))
        near = False
        if day and p["created"]:
            made, _ = meeting_times(p["created"])
            near = made is not None and abs((made - day).days) <= 3
        ranked.append((same_day, ratio >= SIMILAR, ratio, near, p))
    ranked.sort(key=lambda x: (not x[0], not x[1], not x[3], -x[2], x[4]["id"]))

    hits: list[dict[str, Any]] = []
    reads = 0
    for same_day, similar, ratio, near, p in ranked:
        strong = ["題が似ている"] if similar else []
        if len(key) >= MIN_TITLE and key in _norm(p["title"]):
            strong.append("題に同じ会議名")
        if same_day or similar or near:
            body = cache.get(p["id"])
            if p["id"] not in cache:
                if reads >= MAX_BODY_READS:
                    gaps.append("body_read_limit")
                else:
                    reads += 1
                    try:
                        body = cache[p["id"]] = _body_text(reader, p["id"])
                    except Unreadable:
                        body = cache[p["id"]] = None
            if body is None and p["id"] in cache:
                gaps.append("body_unreadable")
            if body:
                if mid and mid in body:
                    strong.append("本文に会議ID")
                if len(key) >= MIN_TITLE and key in _norm(body):
                    strong.append("本文に同じ会議名")
                if (same_day or near) and any("genspark" in ln.lower() and any(c in ln for c in clocks)
                                              for ln in body.splitlines()):
                    strong.append("Genspark の作成時刻が同じ")
        reasons = strong + (["題の日付が同じ"] if same_day else [])
        if strong or (same_day and p["in_place"]):
            hits.append({"title": p["title"], "url": p["url"], "level": "strong" if strong else "weak",
                         "reasons": reasons})
    hits.sort(key=lambda h: (h["level"] != "strong", -len(h["reasons"])))
    gaps = sorted(set(gaps))
    status = "suspected" if hits else "unconfirmed" if gaps else "none"
    return {"status": status, "hits": hits[:5], "gaps": gaps}
