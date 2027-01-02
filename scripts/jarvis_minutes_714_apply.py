#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""714 議事録整理係 — apply の前の組み立て（対象・見送り・二重の確かめ・置き場）。Notion は読むだけ。

番号は試運転（承認待ち）の番号。控え全体の並びは使わない（scan のたびに変わり、取り違えるため）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jarvis_minutes_714_dup as dup714
import jarvis_minutes_714_trial as trial


class SelectionError(ValueError):
    """指定の仕方が違う（何も書かずに止める）。"""


def _load_run(state_dir: Path, run_id: str | None) -> dict[str, Any]:
    path = state_dir / "runs" / run_id / "result.json" if run_id else state_dir / "latest.json"
    try:
        run = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SelectionError(f"試運転の記録を読めない（{run_id or '直近'}）。先に試運転を回すか --id で指定する") from None
    if run.get("sample"):
        raise SelectionError("架空の見本の番号は使えない。--run で本物の試運転を指定する")
    return run


def select_ids(select: str, ids: list[str], run_id: str | None, state_dir: Path, dry_run: bool) -> list[str]:
    """--select（試運転の番号／all）と --id を meeting_id にする。"""
    select = (select or "").strip().lower()
    if ids and select:
        raise SelectionError("--select と --id は片方だけ")
    if ids:
        return list(dict.fromkeys(ids))
    if not select:
        raise SelectionError("--select（試運転の番号／all）か --id を指定する")
    if not (run_id or dry_run):
        raise SelectionError("書き込む時は --run <承認した試運転の run_id> を付ける（番号の取り違えを防ぐ）")
    meetings = _load_run(state_dir, run_id).get("meetings") or []
    if select == "all":
        return [m["meeting_id"] for m in meetings if m.get("status") == "waiting_approval"]
    try:
        n = int(select)
    except ValueError:
        raise SelectionError("--select は番号または all") from None
    if not 1 <= n <= len(meetings):
        raise SelectionError(f"--select 範囲外: 1..{len(meetings)}")
    return [meetings[n - 1]["meeting_id"]]


class Context:
    """置き場の一覧・見送り・二重の確かめを1回だけ読む。"""

    def __init__(self, state_dir: Path, places_path: Path | None, reader: dup714.Reader | None):
        try:
            self.skipped = trial.load_skips(state_dir / trial.SKIP_FILE)["skipped"]
        except (OSError, ValueError):
            raise SelectionError("見送りの記録を読めない。見送りなしとは扱わないので止める") from None
        self.places, self.places_status = trial.load_places(places_path or trial.default_input(trial.PLACES_NAME))
        self.inbox = trial.inbox_place()
        self.reader = reader or trial.real_reader()
        self.index = dup714.read_places(self.reader, self.places, self.inbox)
        self.cache: dict[str, str | None] = {}

    def duplicates(self, proposal: dict[str, Any]) -> dict[str, Any]:
        return dup714.find_duplicates(self.reader, proposal, self.index,
                                      places_status=self.places_status, cache=self.cache)

    def place(self, text: str, chosen: str | None) -> tuple[dict[str, Any], str]:
        """書き先と理由。案が無い・読めない時だけ _Inbox。本人が選んだ先は勝手に変えない。"""
        unreadable = {u["key"] for u in self.index["unreadable"]}
        by_key = {p["key"]: p for p in self.places}
        if chosen:
            if chosen == "inbox":
                return self.inbox, "chosen"
            if chosen not in by_key or chosen in unreadable:
                raise SelectionError(f"置き場 {chosen} は一覧に無いか読めない（勝手に別の所へは書かない）")
            return by_key[chosen], "chosen"
        proposal = trial.propose_place(text, self.places, self.places_status, self.inbox)
        key = (proposal["proposal"] or {}).get("key")
        if key not in by_key:
            return self.inbox, proposal["reason"]
        if key in unreadable:
            return self.inbox, f"unreadable:{key}"
        return by_key[key], proposal["reason"]

    def parent(self, place: dict[str, Any]) -> tuple[dict[str, str], str]:
        """Notion の親と、題の欄の名前（データベースの置き場は欄の名前が違う）。"""
        pid = str(place.get("page_id") or "")
        if place.get("parent_type") != "database":
            return {"page_id": pid}, "title"
        props = self.reader("GET", f"/databases/{pid}", None).get("properties") or {}
        name = next((k for k, v in props.items() if v.get("type") == "title"), None)
        if not name:
            raise dup714.Unreadable("no_title_property")
        return {"database_id": pid}, name
