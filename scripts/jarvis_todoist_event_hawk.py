#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""58_ 段階4: ホーク（Grok 参謀）へは「担当未定・要判断」のイベントだけ回す（決定3）。

正本: docs/AIエージェントチーム/58_自律化_4合図共通仕様とTodoistイベント検知_草案_20261112.md
設定: config/todoist_event_reconcile.yaml の hawk:（段階3と同じファイル＝個人設定は1か所）
列: migration 20261212_todoist_webhook_events_routed_cols.sql（routed_to・routed_at）

判定（すべて満たすときだけ回す）:
- 317 L1 が受けた人のコメント（note:added。自分・AI 記録コメントは 317 が先に除く）
- 317 の既存分類 classify_todoist_comment が「要判断」で、締めの言葉（了承・完了 等）ではない
- タスクに担当が無い: Todoist の担当者（responsible_uid）なし・題名に社員番号【NNN】なし・
  担当系ラベル（要Jarvis連携／要ボス／要ホーク）なし
- 同じタスクをまだ回していない（routed_to=hawk の行が無い）

渡し方: そのタスクに Todoist ラベル「要ホーク」を足すだけ（既存の入口。ホークは朝の確認・平日ルーティンで読む）。
コメント・Slack 投稿・新しい定期は足さない。

記録: 行の routed_to='hawk'・routed_at。ラベルを足せなかったら routed_to='hawk:failed'（取り直さない）。
読取に失敗した回（列がまだ無い等）は「まだ回していない」と扱わず、回さない。

止める: JARVIS_TODOIST_EVENT_HAWK_DISABLE=1
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from jarvis_todoist_event_lifecycle import _iso

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "todoist_event_reconcile.yaml"
ROUTED = "hawk"
ROUTED_FAILED = "hawk:failed"
TODOIST_API = "https://api.todoist.com/api/v1"
DEFAULTS: dict[str, Any] = {
    "label": "要ホーク",
    "owner_title_pattern": r"【\d{3}",
    "owner_labels": ["要Jarvis連携", "要ボス", "要ホーク"],
}

SbReq = Callable[..., Any]


def hawk_disabled() -> bool:
    return (os.environ.get("JARVIS_TODOIST_EVENT_HAWK_DISABLE") or "").strip() in (
        "1",
        "true",
        "yes",
        "on",
    )


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    """設定ファイル全体（hawk: を読む）。読めなければ空＝既定値で動く。"""
    try:
        import yaml  # type: ignore

        d = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def hawk_cfg(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    out = dict(DEFAULTS)
    if cfg is None:
        cfg = load_config()
    sec = cfg.get("hawk") or {}
    if isinstance(sec, dict):
        out.update({k: v for k, v in sec.items() if v is not None})
    return out


def needs_judgment(comment: str) -> bool:
    """317 の分類で「要判断」かつ締めの言葉ではない（#report の判断待ちと同じ見方）。"""
    from jarvis_comment_dispatch import _report_kind, classify_todoist_comment

    kind = classify_todoist_comment(comment)
    return _report_kind({"kind": kind, "comment": comment}) == "要判断"


def task_has_owner(task: dict[str, Any], hc: dict[str, Any]) -> bool:
    if str(task.get("responsible_uid") or "").strip():
        return True
    pat = str(hc.get("owner_title_pattern") or "")
    if pat and re.search(pat, str(task.get("content") or "")):
        return True
    owner_labels = {str(x) for x in (hc.get("owner_labels") or [])}
    return any(str(x) in owner_labels for x in (task.get("labels") or []))


def _token() -> str:
    tok = (os.environ.get("TODOIST_API_TOKEN") or "").strip()
    if not tok:
        raise RuntimeError("TODOIST_API_TOKEN 未設定")
    return tok


def todoist_get_task(task_id: str) -> dict[str, Any] | None:
    """タスク1件。見えない（Jarvis 未共有・削除）なら None。"""
    req = urllib.request.Request(
        f"{TODOIST_API}/tasks/{urllib.parse.quote(task_id)}",
        headers={"Authorization": f"Bearer {_token()}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    return d if isinstance(d, dict) else None


def todoist_set_labels(task_id: str, labels: list[str]) -> None:
    """ラベルを置き換える（v1 の update は labels を丸ごと置き換える＝既存を必ず含める）。"""
    req = urllib.request.Request(
        f"{TODOIST_API}/tasks/{urllib.parse.quote(task_id)}",
        data=json.dumps({"labels": labels}).encode("utf-8"),
        headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


class HawkRouter:
    """317 L1 が処理し終えた人のコメントを見て、担当未定・要判断だけ「要ホーク」を付ける。"""

    def __init__(
        self,
        sb: SbReq,
        *,
        get_task: Callable[[str], dict[str, Any] | None] | None = None,
        set_labels: Callable[[str, list[str]], None] | None = None,
        cfg: dict[str, Any] | None = None,
        now: Callable[[], datetime] | None = None,
        log: Callable[[str], None] = print,
    ) -> None:
        self._sb = sb
        # 既定は呼ぶ時点のモジュール関数（テストで差し替えやすくする）
        self._get_task = get_task or (lambda tid: todoist_get_task(tid))
        self._set_labels = set_labels or (lambda tid, labels: todoist_set_labels(tid, labels))
        self.hc = hawk_cfg(cfg)
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._log = log
        self.counts: dict[str, int] = {}

    def _count(self, key: str) -> str:
        self.counts[key] = self.counts.get(key, 0) + 1
        return key

    def already_routed(self, task_id: str) -> bool | None:
        """同じタスクを回したことがあるか。読めない（列がまだ無い等）なら None。"""
        qs = (
            "todoist_webhook_events?select=id"
            f"&routed_to=in.({ROUTED},{urllib.parse.quote(ROUTED_FAILED, safe='')})"
            f"&event_data->>item_id=eq.{urllib.parse.quote(task_id, safe='')}"
            "&limit=1"
        )
        try:
            rows = self._sb("GET", qs)
        except (Exception, SystemExit):  # noqa: BLE001
            return None
        return bool(rows)

    def route(self, row: dict[str, Any], *, task_id: str, comment: str) -> str:
        """1件を見る。返り値は数え方の名前（routed／owned／not_judgment／already／read_fail／…）。"""
        if hawk_disabled():
            return self._count("disabled")
        if not task_id:
            return self._count("no_task")
        if not needs_judgment(comment):
            return self._count("not_judgment")
        seen = self.already_routed(task_id)
        if seen is None:
            return self._count("read_fail")
        if seen:
            return self._count("already")
        try:
            task = self._get_task(task_id)
        except Exception as exc:  # noqa: BLE001
            self._log(f"hawk: task 読取失敗 task={task_id}: {exc}")
            return self._count("read_fail")
        if not task:
            return self._count("no_task")
        if task_has_owner(task, self.hc):
            return self._count("owned")
        # 行に先に印を付ける（同じ行を Mac と GHA が同時に回さない）
        rid = int(row["id"])
        try:
            got = self._sb(
                "PATCH",
                f"todoist_webhook_events?id=eq.{rid}&routed_to=is.null",
                body={"routed_to": ROUTED, "routed_at": _iso(self._now())},
                prefer="return=representation",
            )
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            self._log(f"hawk: 記録失敗 id={rid}: {exc}")
            return self._count("record_fail")
        if not got:
            return self._count("lost")
        label = str(self.hc.get("label") or DEFAULTS["label"])
        labels = [str(x) for x in (task.get("labels") or [])]
        try:
            self._set_labels(task_id, labels + [label])
        except Exception as exc:  # noqa: BLE001
            self._log(f"hawk: ラベル失敗 task={task_id}: {exc}")
            try:
                self._sb(
                    "PATCH",
                    f"todoist_webhook_events?id=eq.{rid}",
                    body={"routed_to": ROUTED_FAILED},
                    prefer="return=minimal",
                )
            except Exception:  # noqa: BLE001
                pass
            return self._count("label_fail")
        self._log(f"hawk: 要ホーク task={task_id} id={rid}")
        return self._count("routed")
