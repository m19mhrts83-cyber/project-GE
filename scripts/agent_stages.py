#!/usr/bin/env python3
"""社員の段階（6つ）と、工程ごとの実装の書き方（6つ）を1か所から読む（2026-12-06 松野さん決定）。

正の表（機械が読む版）: apps/jarvis-dashboard/config/agent_stages.json
人が読む版: docs/AIエージェントチーム/22_運用状態の識別_20261011.md

status sync・台帳・組織図・週次の変化・社員ビルダーはここを使う（段階の並びを各スクリプトに書き写さない）。
AI は呼ばない。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
# このリポは apps/jarvis-dashboard、配る入れ物（scripts/agent_builder_starter.py）は apps/agent-builder に置く
_CANDIDATES = [ROOT / "apps" / app / "config" / "agent_stages.json" for app in ("jarvis-dashboard", "agent-builder")]
STAGES_JSON = next((p for p in _CANDIDATES if p.is_file()), _CANDIDATES[0])

_DATA: dict[str, Any] = json.loads(STAGES_JSON.read_text(encoding="utf-8"))

STAGES: list[dict[str, Any]] = list(_DATA["stages"])
STAGE_KEYS: tuple[str, ...] = tuple(s["key"] for s in STAGES)  # 候補・設計中・製作中・運用確認・運用・停止
MARKER: dict[str, str] = {s["key"]: s["marker"] for s in STAGES}
ICON: dict[str, str] = {s["key"]: s["icon"] for s in STAGES}
README_PREFIX: dict[str, str] = {s["key"]: s["readme_prefix"] for s in STAGES if s.get("readme_prefix")}
RANK: dict[str, int] = {s["key"]: int(s["rank"]) for s in STAGES if s.get("rank") is not None}
ICONS: tuple[str, ...] = tuple(s["icon"] for s in STAGES)

IMPL: list[dict[str, Any]] = list(_DATA["implementation"])
IMPL_KINDS: tuple[str, ...] = tuple(x["key"] for x in IMPL)  # 未着手・器だけ・試運転・稼働・手動・未確認
IMPL_ACTION: dict[str, str] = {x["key"]: x["action"] for x in IMPL}

# 前方一致で見る順（長い語・「運用確認」を「運用」より先に）
_MATCH_ORDER = ("運用確認", "設計中", "製作中", "運用", "停止", "候補")


def base_status(raw: Any) -> str:
    """registry の status を6段階へ寄せる。

    「停止（318へ統合 2026-12-05）」「廃止（611へ統合）」のように理由付きで書いても
    件数・マーカー・絞り込みは「停止」として扱う（理由は status_detail に残す）。
    """
    t = str(raw or "").strip() or "候補"
    for st in _MATCH_ORDER:
        if t == st or t.startswith(st + "（") or t.startswith(st + "("):
            return st
    if t.startswith("廃止"):
        return "停止"
    return t


def impl_kind(raw: Any) -> str:
    """flow.json の implementation を6つへ寄せる（画面・依頼文用）。

    新しい語はそのまま。移し替え前の古い語（実装済・一部・未実装(提案)）も読めるようにしておく
    （117 のように、移し替えの後に入る flow.json があるため）。古い語の細かい分け方は migrate_impl。
    """
    t = str(raw or "").strip()
    for k in IMPL_KINDS:
        if t == k or t.startswith(k + "（") or t.startswith(k + "("):
            return k
    kind, _ = migrate_impl(t)
    return kind


_NOT_PROD = ("本番未確認", "未確認", "初回", "未検証")


def migrate_impl(raw: Any, node: dict[str, Any] | None = None) -> tuple[str, str]:
    """古い implementation の文字を6つへ移す決まり（2026-12-06 松野さん）。(新しい語, 決め方) を返す。

    決め方: "rule"＝決まりどおり／"run_state"＝「実装済」だが工程の確認欄が本番未確認と読めたので試運転／
    "unclear"＝読めない（未確認にして一覧で報告）。
    - 「実装済」で本番確認済みと読める → 稼働
    - 「実装済（…本番未確認）」 → 試運転（「実環境での初回は次回」なども本番未確認と読む）
    - 「未実装(提案)」 → 未着手 ／「手動」系 → 手動 ／「一部」 → 器だけ
    - 読めない物・「未確認」 → 未確認
    """
    t = str(raw or "").strip()
    if t in IMPL_KINDS:
        return t, "rule"
    if not t or t.startswith("未確認"):
        return "未確認", "rule"
    if t.startswith("未実装"):
        return "未着手", "rule"
    if t.startswith("手動"):
        return "手動", "rule"
    if t.startswith("一部"):
        return "器だけ", "rule"
    if t.startswith("実装済"):
        rest = t[len("実装済"):].strip()
        if rest:
            if any(w in rest for w in _NOT_PROD):
                return "試運転", "rule"
            return "未確認", "unclear"
        n = node or {}
        confirmed = str(n.get("confirmed") or "")
        run_state = str(n.get("run_state") or "").strip()
        if "未確認" in confirmed or run_state in ("未検証", "未実行"):
            return "試運転", "run_state"
        return "稼働", "rule"
    return "未確認", "unclear"


def stage_info(status: Any) -> dict[str, Any] | None:
    st = base_status(status)
    for s in STAGES:
        if s["key"] == st:
            return s
    return None
