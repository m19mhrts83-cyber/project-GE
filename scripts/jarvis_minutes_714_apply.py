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


def select_ids(select: str, ids: list[str], run_id: str | None, state_dir: Path, dry_run: bool,
               chosen: str | None = None) -> tuple[list[str], dict[str, str | None] | None]:
    """--select（試運転の番号／all）と --id を meeting_id にする。

    戻りの2つ目は承認した回の置き場の案（meeting_id → key）。回を見ない dry-run などでは None。
    書く時は回の案を使い、apply で案を作り直さない（本人が見た md とずれるため）。
    """
    select = (select or "").strip().lower()
    if ids and select:
        raise SelectionError("--select と --id は片方だけ")
    if not ids and not select:
        raise SelectionError("--select（試運転の番号／all）か --id を指定する")
    if not run_id and not dry_run and not (ids and chosen):
        raise SelectionError("書き込む時は --run <承認した試運転の run_id> を付ける（--id は --place で置き場を決めても可）")
    if ids and not run_id:
        return list(dict.fromkeys(ids)), None
    meetings = _load_run(state_dir, run_id).get("meetings") or []
    places = {m["meeting_id"]: (m.get("place") or {}).get("key") for m in meetings}
    if select == "all":
        return [m["meeting_id"] for m in meetings if m.get("status") == "waiting_approval"], places
    if ids:
        wanted = list(dict.fromkeys(ids))
        by_id = {m["meeting_id"]: m for m in meetings}
        for mid in wanted:
            _require_approval(by_id.get(mid), f"会議 {mid[:8]}")
        return wanted, places
    try:
        n = int(select)
    except ValueError:
        raise SelectionError("--select は番号または all") from None
    if not 1 <= n <= len(meetings):
        raise SelectionError(f"--select 範囲外: 1..{len(meetings)}")
    _require_approval(meetings[n - 1], f"番号 {n}")
    return [meetings[n - 1]["meeting_id"]], places


def _require_approval(meeting: dict[str, Any] | None, label: str) -> None:
    """承認待ち（承認用 md を出した物）だけ書ける。整理待ち・失敗は本人が本文を見ていない。"""
    if meeting is None:
        raise SelectionError(f"{label} はその試運転に無い")
    status = meeting.get("status")
    if status != "waiting_approval":
        why = {"waiting_curate": "整理待ちで、承認用の本文を出していない",
               "failed": "その回の組み立てに失敗している"}.get(status, "承認待ちではない")
        raise SelectionError(f"{label} は書けない（{status}: {why}）。試運転をやり直して本文を確かめる")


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

    def proposed_key(self, text: str) -> str | None:
        """承認した回が無い時（dry-run・--id と --place）だけ使う案。"""
        return (trial.propose_place(text, self.places, self.places_status, self.inbox)["proposal"] or {}).get("key")

    def place(self, key: str | None) -> dict[str, Any]:
        """書き先。一覧が壊れた・一覧から消えた・読めない時は、別の所へ書かずに止める。"""
        if key == "inbox":
            return self.inbox
        if self.places_status == "broken":
            raise SelectionError("置き場の一覧を読めないので書かない（_Inbox とは決めない）。一覧を直すか --place inbox")
        if not key:
            raise SelectionError("置き場の案が無い回なので書かない。--place で指定する")
        found = next((p for p in self.places if p["key"] == key), None)
        if found is None:
            raise SelectionError(f"置き場 {key} が一覧に無いので書かない。--place で指定し直す")
        if key in {u["key"] for u in self.index["unreadable"]}:
            raise SelectionError(f"置き場 {key} を読めないので書かない。連携の接続を直すか --place で指定し直す")
        return found

    def parent(self, place: dict[str, Any]) -> tuple[dict[str, str], str]:
        """Notion の親と、題の欄の名前（データベースの置き場は欄の名前が違う）。書く前に確かめる。"""
        pid = str(place.get("page_id") or "").strip()
        if not pid:
            raise SelectionError(f"置き場 {place.get('key')} の id が空なので書かない"
                                 "（config/notion_phone_meeting.yaml の inbox_page_id か置き場の一覧）")
        if place.get("parent_type") != "database":
            return {"page_id": pid}, "title"
        try:
            props = self.reader("GET", f"/databases/{pid}", None).get("properties") or {}
        except dup714.Unreadable as e:
            raise SelectionError(f"置き場 {place.get('key')} を読めないので書かない（{e}）") from None
        name = next((k for k, v in props.items() if v.get("type") == "title"), None)
        if not name:
            raise SelectionError(f"置き場 {place.get('key')} に題の欄が無いので書かない")
        return {"database_id": pid}, name
