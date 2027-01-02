#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""318 Todoist消化係 — 開始チェック → 基準・履歴の読込 → 抽出 → 変化なし除外 → 3分類 → 内部ログ.

設計の正本: FlowForge flow_HMy15MUxWiSpw5QgAPYa_8e4（承認済み 15 ノード）。
社員フォルダ: docs/AIエージェントチーム/300_品質・タスク運用管理室/318_Todoist消化係/

守ること（コードで縛る）:
- 扱うのは「同時3件」の枠の中だけ（config/todoist_318_slot.yaml・jarvis_todoist_318_slot.in_slot）。
  枠の外は拾わない・コメントしない・DM で聞かない・/313/bulk と週次に載せない。本人の答えの取り込みは枠に関係なく動く
- Todoist の読取は GET だけ（TodoistReader に書き込みの口が無い）。完了・削除・期限変更の口はどこにも作らない
- Todoist への書き込みは【318】コメントの追記だけ（jarvis_todoist_318_comment.py・--write-comments の時だけ・既定オフ）
- Slack・/313/bulk・週次へは --send-slack／--publish の時だけ（既定は案の保存）
- 起動は手動。定時（--trigger schedule）は朝枠の担当が 318 の時だけ動く（jarvis_todoist_morning_slot.py）。launchd は未登録
- ① の自律実行は --execute-auto の時だけ（jarvis_todoist_318_work.py。材料出し → Claude Code → 取り込み。調査・資料確認・文面下書きまで）
  付けない時は「やる予定の内容」を planned_action に記録するだけ
- 1 回 最大 90 分・処理 15 件（MAX_MINUTES／MAX_TASKS）。①の作業に新しく着手するのは 60 分まで（WORK_MAX_MINUTES）

使い方（Mac）:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_318_triage.py run --dry-run   # 履歴は更新しない
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_318_triage.py run             # 履歴も更新（読むだけ）
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_318_triage.py status
  # AI（この実行の Claude Code）で分類を見直す時:
  #   run --dry-run --emit-packet → .jarvis_state/todoist_318/packet.json を読んで answers.json を書く
  #   run --ai-answers .jarvis_state/todoist_318/answers.json

置き場（git 管理外・private_paths の .jarvis_state/**）: .jarvis_state/todoist_318/
  history.json … task_id ごとの前回の状態（ハッシュだけ・題は書かない）
  runs/<run_id>.json … 1 回分の内部ログ（分類根拠・採用基準・判断案・停止理由・次回再評価条件・報告案）
  packet.json … AI 分類用の材料（題・説明を含む。非公開の置き場だけ）
  run.lock … 排他 ／ STOP … 置けば停止スイッチ
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Protocol
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_todoist_313_judgment as jd313  # noqa: E402  （指紋照合を再利用）
import jarvis_todoist_318_handoff as ho  # noqa: E402  （Phase 2: /313/bulk・週次・通知の部品）
import jarvis_todoist_318_comment as cm  # noqa: E402  （Phase 3 準備: 【318】コメント。--write-comments の時だけ）
import jarvis_todoist_morning_slot as ms  # noqa: E402  （Phase 3 準備: 10:30 の朝枠を 313 0.5 と取り合わない）
import jarvis_todoist_318_work as wk  # noqa: E402  （①自律実行 2-1・2-2。--execute-auto の時だけ）
import jarvis_todoist_318_done as dn  # noqa: E402  （済み検出: 根拠つきの「済みらしい」印と大佐向けの一覧）
import jarvis_todoist_318_ask_once as ao  # noqa: E402
import jarvis_todoist_318_watch_ask as wa  # noqa: E402  （答え待ちを1日3件ずつ番号選択 DM で聞く・読み戻しの直し）
import jarvis_todoist_318_slot as sl  # noqa: E402  （「同時3件」の枠の判定・枠の外の知らせ）
from jarvis_todoist_mark import AI_MARK, REQUESTED_MARK, strip_mark  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
AGENT_ID = "318"
AGENT_ROLE = "Todoist消化"
PHASE = "phase3-auto"
HOLD_AFTER_DEFER_DAYS = 14  # /313/bulk で「残す」を選んだら、この日数たってから再評価（cleanup_bulk の HOLD_DAYS と同じ）
MAX_TASKS = 15  # 1日に分類・着手する件数の上限（2026-11-27 件119: 5→15）
MAX_MINUTES = 90  # 1回の実行の上限（15件に合わせて60→90）
WORK_MAX_MINUTES = 60  # ①の作業（自律実行）に新しく着手してよい時間の上限。これを過ぎたら新しく着手しない
# 古い物の拾い方の設定。正本は config/todoist_318_pick.yaml（ここは読めない時の既定値）
OLD_PICK_STALE = 3  # 毎回、期日ありで OLD_DAYS 日以上変化がない物から拾う件数
OLD_PICK_NODUE = 3  # 毎回、期限なしの古い物から拾う件数
OLD_DAYS = 30
OLD_PICK_COOLDOWN_DAYS = 30  # 一度拾った物を拾い直さない日数
PICK_CONFIG = REPO / "config" / "todoist_318_pick.yaml"
COMMENT_FETCH_CAP = 30  # 変化確認でコメントを読む上限（API の呼びすぎ防止。残りは繰越）
DEADLINE_SOON_DAYS = 3
OWN_COMMENT_PREFIX = "【318】"  # 自分のコメントは変化に数えない（Phase 3 の循環防止）
# 317 の受領の返し（元のコメントを引用するだけで新しい情報が無い）も変化に数えない。
# これを数えると、コメントが付くたびに 317 の返しでもう一度「変化あり」になる（2026-11-23 実データで確認）
ACK_COMMENT_PREFIXES = ("【AIチーム】見たよ", "【完了】本人回答", "【本人回答】")  # 後ろ2つは本人の答えの記録（reflect と 318 が書く）
WINDOW_313 = ((10, 15), (11, 30))  # 313 0.5（毎朝 10:30 ごろ）と重ねない時間帯
API_BASE = "https://api.todoist.com/api/v1"

CATEGORY_TEXT = {"1": "①AIのみ", "2": "②松野さんの判断", "3": "③本人操作"}
PROPOSAL_TEXT = {
    "1": "自律実行の対象（まだ実行しない。やる予定の内容を planned_action に記録。Todoist は閉じない）",
    "2": "松野さんに一言判断を依頼（/313/bulk の待ちに入れる。載るのは --publish の時だけ）",
    "3": "312 の週次計画（今週の9件）へ既存タスクのまま渡す（載るのは --publish の時だけ）",
}
NEXT_RECHECK = "題・説明・期限・締切・優先度・ラベル・コメント（【318】以外）・本人回答・親子の依存のどれかが変わったら再評価"

# 重要度は「部分文字列」ではなく、ラベル完全一致・題の【】[] タグ・Todoist の優先度で見る（313 の誤判定の修正）
IMPORTANT_LABELS = {"要ボス", "緊急", "優先1", "重要"}
IMPORTANT_TAGS = {"要ボス", "緊急", "優先1", "至急", "重要"}
# 外との約束・行事・支払いの期日（312 weekly_pick.HARD_RE と同じ語。重大な期限を先に）
HARD_WORDS = ("期限", "締切", "〆切", "振込", "支払", "引落", "説明会", "入試", "行事", "参加証", "更新前")
FAMILY_LABELS = {"kazoku", "family"}
URL_RE = re.compile(r"https?://\S+")
TAG_RE = re.compile(r"[【\[]([^】\]]{1,20})[】\]]")


def now_jst() -> datetime:
    return datetime.now(JST)


def _h(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# 失敗の型
# ---------------------------------------------------------------------------


class SafeStop(Exception):
    """処理せずに止める。result は failed（停止スイッチだけ stopped）。"""

    def __init__(self, code: str, reason: str, result: str = "failed"):
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.result = result


# ---------------------------------------------------------------------------
# Todoist（GET だけ）
# ---------------------------------------------------------------------------


class Reader(Protocol):
    def get(self, path: str) -> Any: ...


class TodoistReader:
    """GET だけの読み口。書き込みのメソッドは作らない（Phase 1 の約束）。"""

    def __init__(self, token: str, timeout: int = 40):
        self._token = token
        self._timeout = timeout
        self.calls = 0

    def get(self, path: str) -> Any:
        self.calls += 1
        req = urllib.request.Request(
            API_BASE + path,
            headers={"Authorization": f"Bearer {self._token}"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=self._timeout) as r:
            raw = r.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else {}


def paginate(reader: Reader, path: str, *, limit: int = 200, max_pages: int = 30) -> list[dict]:
    """v1 の next_cursor を最後まで辿る。上限に当たったら途中までを返さず止める（読取不完全＝失敗）。"""
    out: list[dict] = []
    cursor = ""
    sep = "&" if "?" in path else "?"
    for _ in range(max_pages):
        q = f"{path}{sep}limit={limit}" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        d = reader.get(q)
        if isinstance(d, list):
            out.extend(d)
            return out
        if not isinstance(d, dict) or "results" not in d:
            raise SafeStop("read_shape", f"Todoist の応答の形が想定外（{path.split('?')[0]}）")
        out.extend(d.get("results") or [])
        cursor = str(d.get("next_cursor") or "")
        if not cursor:
            return out
    raise SafeStop("read_truncated", f"ページ上限（{max_pages}）に達した。途中までの件数では判断しない")


# ---------------------------------------------------------------------------
# 置き場
# ---------------------------------------------------------------------------


@dataclass
class Paths:
    state_dir: Path

    @property
    def root(self) -> Path:
        return self.state_dir / "todoist_318"

    @property
    def history(self) -> Path:
        return self.root / "history.json"

    @property
    def runs(self) -> Path:
        return self.root / "runs"

    @property
    def lock(self) -> Path:
        return self.root / "run.lock"

    @property
    def stop(self) -> Path:
        return self.root / "STOP"

    @property
    def packet(self) -> Path:
        return self.root / "packet.json"

    @property
    def bulk_queue(self) -> Path:
        return self.root / "bulk_queue.json"

    @property
    def weekly_handoff(self) -> Path:
        return self.root / "weekly_handoff.json"

    @property
    def drafts(self) -> Path:
        return self.root / "drafts"

    @property
    def cleanup_313(self) -> Path:
        return self.state_dir / "todoist_313_cleanup.json"

    @property
    def weekly_313(self) -> Path:
        return self.state_dir / "todoist_313_weekly.json"

    @property
    def judgments_313(self) -> Path:
        return self.state_dir / "todoist_313_judgments.json"

    @property
    def work(self) -> Path:
        return self.root / "work"  # ①自律実行の材料・成果物（git 管理外）

    @property
    def work_packet(self) -> Path:
        return self.work / "packet.json"

    @property
    def agent_locks(self) -> Path:
        return self.state_dir / "agent_run_locks.json"


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_json_strict(path: Path, what: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except Exception as e:  # noqa: BLE001
        raise SafeStop("basis_unreadable", f"{what} が読めない（{type(e).__name__}）") from e


# ---------------------------------------------------------------------------
# 開始チェック
# ---------------------------------------------------------------------------


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def acquire_lock(paths: Paths, run_id: str) -> None:
    paths.root.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"run_id": run_id, "pid": os.getpid(), "started_at": now_jst().isoformat(timespec="seconds")})
    try:
        fd = os.open(paths.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        info: dict[str, Any] = {}
        try:
            info = json.loads(paths.lock.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
        pid = int(info.get("pid") or 0)
        state = "実行中" if pid and _pid_alive(pid) else "前回が異常終了した可能性"
        raise SafeStop(
            "lock_busy",
            f"排他: ロックあり（{state}・run={info.get('run_id', '?')}）。確かめてから `unlock --force`",
        )
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(body)


def release_lock(paths: Paths, run_id: str) -> None:
    try:
        info = json.loads(paths.lock.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return
    if info.get("run_id") == run_id:
        paths.lock.unlink(missing_ok=True)


def stop_switch_on(paths: Paths, env: dict[str, str]) -> str:
    if (env.get("TODOIST_318_STOP") or "").strip().lower() in ("1", "true", "on", "yes"):
        return "環境変数 TODOIST_318_STOP"
    if paths.stop.exists():
        return f"停止ファイル {paths.stop.name}"
    return ""


def check_313_overlap(paths: Paths, now: datetime, allow_window: bool) -> None:
    """313 0.5 との二重起動を防ぐ。313 のロックが running、または 10:15–11:30 の枠内なら止める。"""
    if paths.agent_locks.is_file():
        try:
            data = json.loads(paths.agent_locks.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            raise SafeStop("lock_313_unreadable", f"作業ロック表が読めない（{type(e).__name__}）") from e
        for k, row in ((data or {}).get("locks") or {}).items():
            if isinstance(row, dict) and str(row.get("agent_id")) == "313" and row.get("status") == "running":
                raise SafeStop("overlap_313", "313 が実行中（作業ロック表）。二重起動しない")
    if not allow_window:
        (h1, m1), (h2, m2) = WINDOW_313
        t = (now.hour, now.minute)
        if (h1, m1) <= t <= (h2, m2):
            raise SafeStop("overlap_313_window", "313 0.5（10:30 ごろ）の時間帯。重ねない（--allow-313-window で外す）")


def preflight(
    paths: Paths,
    env: dict[str, str],
    reader_factory: Callable[[str], Reader],
    *,
    now: datetime,
    allow_313_window: bool,
) -> tuple[Reader, dict[str, Any], dict[str, Any]]:
    """停止スイッチ・313との重なり・Todoist 接続・本人権限。ロックは呼び出し側で先に取る。"""
    checks: dict[str, Any] = {}
    why = stop_switch_on(paths, env)
    if why:
        raise SafeStop("stop_switch", f"停止スイッチが有効（{why}）", result="stopped")
    checks["stop_switch"] = "off"
    check_313_overlap(paths, now, allow_313_window)
    checks["overlap_313"] = "none"
    tok = (env.get("TODOIST_API_TOKEN_OWNER") or "").strip()
    if not tok:
        raise SafeStop("no_owner_token", "本人権限のトークン（TODOIST_API_TOKEN_OWNER）が無い。分身トークンでは読まない")
    reader = reader_factory(tok)
    try:
        user = reader.get("/user")
    except urllib.error.HTTPError as e:
        code = "permission" if e.code in (401, 403) else "todoist_http"
        raise SafeStop(code, f"Todoist 接続・権限の確認に失敗（HTTP {e.code}）") from e
    except Exception as e:  # noqa: BLE001
        raise SafeStop("todoist_connect", f"Todoist に接続できない（{type(e).__name__}）") from e
    if not isinstance(user, dict) or not user.get("id"):
        raise SafeStop("permission", "Todoist のユーザー情報が取れない（本人権限を確かめられない）")
    checks["todoist"] = "ok"
    checks["owner_permission"] = "ok"
    return reader, checks, user


# ---------------------------------------------------------------------------
# 1-1 採用済み基準・判断履歴
# ---------------------------------------------------------------------------


@dataclass
class Rule:
    id: str
    status: str
    category: str
    decision_id: str
    source: str
    title_any: list[str] = field(default_factory=list)
    labels_any: list[str] = field(default_factory=list)
    marks_any: list[str] = field(default_factory=list)
    tags_any: list[str] = field(default_factory=list)
    is_default: bool = False  # 当たる語が無い時の既定（①）。62_「聞く基準」: 実務的・影響が小さい・戻せる物は AI で進める


@dataclass
class Basis:
    rules: list[Rule]
    ignored_rules: int
    judgments_313: dict[str, Any]
    history: dict[str, Any]
    first_run: bool
    owner_answers: dict[str, dict[str, str]] = field(default_factory=dict)

    @property
    def adopted_ids(self) -> list[str]:
        return [r.decision_id for r in self.rules if r.status == "adopted"]


def load_criteria(path: Path) -> tuple[list[Rule], int]:
    try:
        import yaml  # type: ignore
    except ImportError as e:
        raise SafeStop("basis_unreadable", "PyYAML が無いので基準を読めない") from e
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise SafeStop("basis_missing", f"基準ファイルが無い（{path.name}）") from e
    except Exception as e:  # noqa: BLE001
        raise SafeStop("basis_unreadable", f"基準ファイルが壊れている（{type(e).__name__}）") from e
    rows = (data or {}).get("rules") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise SafeStop("basis_unreadable", "基準ファイルに rules が無い")
    rules: list[Rule] = []
    ignored = 0
    for r in rows:
        if not isinstance(r, dict):
            raise SafeStop("basis_unreadable", "基準の行の形が想定外")
        status = str(r.get("status") or "")
        cat = str(r.get("category") or "")
        if status not in ("adopted", "proposed"):
            ignored += 1  # 未判断・見送り・取消は使わない
            continue
        if cat not in ("1", "2", "3", "large"):
            raise SafeStop("basis_unreadable", f"基準 {r.get('id')} の category が想定外")
        if status == "adopted" and not r.get("decision_id"):
            raise SafeStop("basis_unreadable", f"採用済み基準 {r.get('id')} に decision_id が無い")
        m = r.get("match") or {}
        words = [str(x) for x in (m.get("title_any") or [])]
        is_default = bool(r.get("default"))
        if is_default and (cat != "1" or status != "adopted"):
            raise SafeStop("basis_unreadable", f"基準 {r.get('id')} の default は採用済みの①だけ")
        if any(len(w) < 2 for w in words):
            raise SafeStop("basis_unreadable", f"基準 {r.get('id')} に1文字の語（誤判定のもと）")
        rules.append(
            Rule(
                id=str(r.get("id")),
                status=status,
                category=cat,
                decision_id=str(r.get("decision_id") or ""),
                source=str(r.get("source") or ""),
                title_any=words,
                labels_any=[str(x) for x in (m.get("labels_any") or [])],
                marks_any=[str(x) for x in (m.get("marks_any") or [])],
                tags_any=[str(x) for x in (m.get("tags_any") or [])],
                is_default=is_default,
            )
        )
    return rules, ignored


def _wrote_history(run_log: Path) -> bool:
    try:
        d = json.loads(run_log.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return True  # 読めない内部ログは「書いたかもしれない」側に倒す（履歴が消えたのを見逃さない）
    return d.get("mode") == "live" and d.get("result") in ("success", "partial")


def load_basis(paths: Paths, criteria_path: Path) -> Basis:
    rules, ignored = load_criteria(criteria_path)
    # 313 の判断履歴（「残す」＝本人の確定判断）。無い・壊れているは安全停止
    try:
        j313 = read_json_strict(paths.judgments_313, "313 の判断履歴")
    except FileNotFoundError as e:
        raise SafeStop("basis_missing", "313 の判断履歴（todoist_313_judgments.json）が無い") from e
    if not isinstance(j313, dict):
        raise SafeStop("basis_unreadable", "313 の判断履歴の形が想定外")
    j313.setdefault("keep", {})
    # 318 自身の履歴。初回だけ無くてよい（runs が既にあるのに無いのは異常）
    first_run = False
    try:
        hist = read_json_strict(paths.history, "318 の判断履歴")
    except FileNotFoundError:
        if paths.runs.is_dir() and any(paths.runs.glob("*.json")):
            # 履歴を書くのは本実行の success／partial だけ。止まった・失敗した回（朝枠の見送りなど）は数えない
            if any(_wrote_history(p) for p in paths.runs.glob("*.json")):
                raise SafeStop("basis_missing", "318 の判断履歴が無い（過去の本実行はある）。消えた可能性")
        hist = {"tasks": {}}
        first_run = True
    if not isinstance(hist, dict) or not isinstance(hist.get("tasks", {}), dict):
        raise SafeStop("basis_unreadable", "318 の判断履歴の形が想定外")
    hist.setdefault("tasks", {})
    return Basis(rules=rules, ignored_rules=ignored, judgments_313=j313, history=hist, first_run=first_run)


# ---------------------------------------------------------------------------
# 1-2 対象タスクの抽出（313 の順位付けを直したもの）
# ---------------------------------------------------------------------------


def _d(s: Any) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def due_of(t: dict) -> date | None:
    return _d((t.get("due") or {}).get("date"))


def deadline_of(t: dict) -> date | None:
    return _d((t.get("deadline") or {}).get("date"))


def clean_title(t: dict) -> str:
    return URL_RE.sub(" ", strip_mark(str(t.get("content") or "")))


def title_tags(t: dict) -> set[str]:
    return {m.strip() for m in TAG_RE.findall(str(t.get("content") or ""))}


def is_important(t: dict) -> bool:
    labels = {str(x) for x in (t.get("labels") or [])}
    return bool(labels & IMPORTANT_LABELS or title_tags(t) & IMPORTANT_TAGS)


def is_hard(t: dict) -> bool:
    """外との約束・行事・支払いの期日。312 weekly_pick.is_hard と同じ考え（URL を除いてから語を見る）。"""
    if deadline_of(t):
        return True
    labels = {str(x) for x in (t.get("labels") or [])}
    title = clean_title(t)
    return bool(due_of(t) and (labels & FAMILY_LABELS or any(w in title for w in HARD_WORDS)))


def is_mine_open(t: dict, user_id: str) -> bool:
    """未完了で、担当が本人か未割当。"""
    if t.get("checked") or t.get("is_deleted") or t.get("completed_at"):
        return False
    return t.get("responsible_uid") in (None, "", user_id)


def candidate_filter(tasks: list[dict], user_id: str, today: date) -> list[dict]:
    """今日まで（今日＋期限切れ）か、締切（deadline）が近い未完了。担当は自分か未割当。"""
    out = []
    for t in tasks:
        if not is_mine_open(t, user_id):
            continue
        du, dl = due_of(t), deadline_of(t)
        if (du and du <= today) or (dl and dl <= today + timedelta(days=DEADLINE_SOON_DAYS)):
            out.append(t)
    return out


def _added_or_updated(t: dict) -> date | None:
    return max([d for d in (_d(t.get("updated_at")), _d(t.get("added_at"))) if d], default=None)


def activity_day(value: Any) -> date | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (stamp.astimezone(JST) if stamp.tzinfo else stamp).date()
    except ValueError:
        return None


def colonel_stale(
    active: list[dict], user_id: str, basis: Basis, reader: Reader,
    known_comments: dict[str, list[dict]], remaining_reads: int,
    within_time: Callable[[], bool], started: datetime,
) -> tuple[list[dict], dict[str, int]]:
    """分類の上限とは別に未完了一覧を確認し、コメントの読取は残り枠内で行う。"""
    history = basis.history["tasks"]
    cutoff = started.date() - timedelta(days=OLD_DAYS)
    items = []
    unknown = set()
    new = 0
    flagged = set()
    # 要読取の件が上限を超えたら、次の回はまだ確認していない件を先に見る。
    for task in sorted(active, key=lambda t: (history.get(str(t["id"])) or {}).get("stale_comments_checked", "")):
        tid = str(task["id"])
        if (task.get("checked") or task.get("completed_at") or task.get("is_deleted")
                or task.get("responsible_uid") not in (None, "", user_id)):
            continue
        last = activity_day(task.get("updated_at") or task.get("added_at"))
        if last is None:
            unknown.add(tid)
            continue
        if last > cutoff:
            continue
        row = history.setdefault(tid, {})
        count = note_count_of(task)
        signature = [count, task.get("updated_at")]
        if tid in known_comments:
            comments = known_comments[tid]
        elif count == "0":
            comments = []
        elif count and row.get("stale_comment_signature") == signature:
            comments = None  # 同じ更新日時・件数で確認済み
        elif remaining_reads > 0 and within_time():
            remaining_reads -= 1
            row["stale_comments_checked"] = started.isoformat()
            try:
                comments = paginate(reader, f"/comments?task_id={urllib.parse.quote(tid)}", limit=100)
            except Exception:
                unknown.add(tid)
                continue
        else:
            unknown.add(tid)
            continue
        if comments is not None:
            days = [activity_day(c.get("posted_at")) for c in comments if not c.get("is_deleted")]
            if None in days:
                unknown.add(tid)
                continue
            row["stale_latest_comment"] = max(days).isoformat() if days else None
            row["stale_comment_signature"] = signature
        last = max(last, _d(row.get("stale_latest_comment")) or last)
        if last > cutoff:
            continue
        flagged.add(tid)
        if not row.get("stale_since"):
            new += 1
            row["stale_since"] = started.date().isoformat()
        row["stale_for_colonel"] = True
        row["stale_last_activity_day"] = last.isoformat()
        answer = basis.owner_answers.get(tid) or row.get("owner_answer") or {}
        items.append({"task_id": tid, "title": task.get("content", ""), "last_activity_day": last.isoformat(),
                      "owner_answer": answer.get("action")})
    for tid, row in history.items():
        if tid not in flagged and row.get("stale_since"):
            for key in ("stale_for_colonel", "stale_since", "stale_last_activity_day"):
                if key != "stale_since" or tid not in unknown:
                    row.pop(key, None)
    return items, {"new": new, "continuing": len(items) - new, "unknown": len(unknown)}


def last_change_day(t: dict, row: dict[str, Any]) -> date | None:
    """最後に変化があった日: Todoist の更新日・作成日と、318 が最後に分類し直した日の新しい方。"""
    return max([d for d in (_added_or_updated(t), _d(str(row.get("last_evaluated") or "")[:10])) if d], default=None)


def load_pick_settings(path: Path | None = None) -> dict[str, int]:
    """古い物の拾い方の設定（config/todoist_318_pick.yaml）。読めない・形が違う項目は既定値（拾いを止めない）。"""
    out = {"old_stale_per_day": OLD_PICK_STALE, "old_days": OLD_DAYS,
           "old_cooldown_days": OLD_PICK_COOLDOWN_DAYS, "old_nodue_per_day": OLD_PICK_NODUE}
    try:
        import yaml  # type: ignore  # noqa: PLC0415

        data = yaml.safe_load((path or PICK_CONFIG).read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return out
    for k in out:
        v = data.get(k) if isinstance(data, dict) else None
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            out[k] = v
    return out


def pick_old(
    tasks: list[dict], user_id: str, today: date, history: dict[str, Any], exclude: set[str],
    settings: dict[str, int] | None = None,
) -> list[tuple[dict, str]]:
    """毎回拾う古い物（見る範囲を「期限今日以前」だけにしない・2026-11-27 件119／2026-12-23 件590）。

    - old_stale: 期限か締切があって、old_days 日以上変化がない物 old_stale_per_day 件。**動きが古い順**。
      期限が過ぎた物（毎日の候補に入っている物）も対象にする（以前は候補を除いたので、残るのは「期限が先」だけだった）。
      一度拾った物は old_cooldown_days 日は拾い直さない（同じ候補が毎日ループして見えるのを避ける）
    - old_nodue: 期限なしで作成から old_days 日以上たった物 old_nodue_per_day 件。最後に見た日が古い物から
    件数・日数は config/todoist_318_pick.yaml（load_pick_settings）。
    """
    cfg = settings or load_pick_settings()
    n_stale, n_nodue = cfg["old_stale_per_day"], cfg["old_nodue_per_day"]

    def eligible(t: dict) -> bool:
        return is_mine_open(t, user_id)

    def order(t: dict) -> tuple:
        row = history.get(str(t.get("id"))) or {}
        return (str(row.get("last_examined") or ""), str(last_change_day(t, row) or ""), str(t.get("id")))

    def stale_order(t: dict) -> tuple:
        return (str(last_change_day(t, history.get(str(t.get("id"))) or {}) or ""), str(t.get("id")))

    def cooling(t: dict) -> bool:
        last = _d(str((history.get(str(t.get("id"))) or {}).get("last_old_pick") or ""))
        return last is not None and (today - last).days < cfg["old_cooldown_days"]

    cutoff = today - timedelta(days=cfg["old_days"])
    stale = [t for t in tasks if eligible(t) and (due_of(t) or deadline_of(t)) and not cooling(t)
             and (lc := last_change_day(t, history.get(str(t.get("id"))) or {})) is not None and lc <= cutoff]
    picked: list[tuple[dict, str]] = [(t, "old_stale") for t in sorted(stale, key=stale_order)[:n_stale]]
    taken = {str(t.get("id")) for t, _ in picked}
    nodue = [t for t in tasks if eligible(t) and str(t.get("id")) not in taken and str(t.get("id")) not in exclude
             and not due_of(t) and not deadline_of(t)
             and (ad := _d(t.get("added_at"))) is not None and ad <= cutoff]
    picked += [(t, "old_nodue") for t in sorted(nodue, key=order)[:n_nodue]]
    return picked


def rank_key(t: dict, today: date, history: dict[str, Any]) -> tuple:
    """並べ順。313 の点数（min(超過日,60)＋部分一致の加点）を、段のある並べ方に置き換えた。

    1. 段: 締切が過ぎた／3日以内・外との約束の期日 → 今日の割り振り（週次予定） → ほかの期限切れ
    2. Todoist の優先度（p1 が先）
    3. 重要の印（ラベル完全一致・題の【】タグだけ。「高い」の「高」のような部分一致はしない）
    4. 最後に見た日が古い（まだ見ていない）ものを先に … 同点が毎日同じ5件に集中するのを防ぐ
    5. 超過日数（深い方が先・上限なし） 6. task_id（並びを毎回同じにする）
    """
    du, dl = due_of(t), deadline_of(t)
    if (dl and dl <= today + timedelta(days=DEADLINE_SOON_DAYS)) or (is_hard(t) and du and du <= today):
        tier = 0
    elif du == today:
        tier = 1
    else:
        tier = 2
    prio = int(t.get("priority") or 1)
    row = history.get(str(t.get("id"))) or {}
    last_seen = str(row.get("last_examined") or "")  # 空＝見ていない＝先
    over = (today - du).days if du else 0
    return (tier, -prio, 0 if is_important(t) else 1, last_seen, -over, str(t.get("id")))


def rank(tasks: list[dict], today: date, history: dict[str, Any]) -> list[dict]:
    return sorted(tasks, key=lambda t: rank_key(t, today, history))


# ---------------------------------------------------------------------------
# 1-3 前回から変化なしの除外
# ---------------------------------------------------------------------------


def dependency_sig(t: dict, children: dict[str, list[str]]) -> str:
    kids = sorted(children.get(str(t.get("id")), []))
    return _h(t.get("parent_id") or "", ",".join(kids))


def _ignored_comment(c: dict) -> bool:
    body = str(c.get("content") or "").lstrip()
    return body.startswith(OWN_COMMENT_PREFIX) or body.startswith(ACK_COMMENT_PREFIXES) or sl.is_done_wait(body)


def note_count_of(t: dict) -> str:
    v = t.get("note_count")
    return "" if v is None else str(v)


def snapshot(
    t: dict,
    comments: list[dict] | None,
    children: dict[str, list[str]],
    owner_answer: str,
    *,
    comments_hash: str = "",
    ignore_labels: set[str] | frozenset[str] = frozenset(),
) -> dict[str, str]:
    """比べる項目ごとのハッシュ。題そのものは残さない。

    comments=None は「コメント数が前回と同じなので読まなかった」時。前回のハッシュ（comments_hash）を引き継ぐ。
    """
    du = (t.get("due") or {}) if isinstance(t.get("due"), dict) else {}
    if comments is None:
        c_hash = comments_hash
    else:
        others = [c for c in comments if not _ignored_comment(c)]
        c_hash = _h(len(others), ",".join(f"{c.get('id')}:{c.get('posted_at') or ''}" for c in others))
    return {
        "content": _h(t.get("content") or "", t.get("description") or ""),
        "due": _h(du.get("date") or "", du.get("is_recurring") or "", (t.get("deadline") or {}).get("date") or ""),
        "priority": str(t.get("priority") or ""),
        "labels": _h(",".join(sorted(str(x) for x in (t.get("labels") or []) if str(x) not in ignore_labels))),
        "comments": c_hash,
        "note_count": note_count_of(t),
        "owner_answer": _h(owner_answer),
        "dependency": dependency_sig(t, children),
    }


def owner_answer_sig(task_id: str, basis: Basis) -> str:
    """本人回答: 313 の「残す」記録 ＋ owner_decisions（/313/bulk・20:00 ボタン）の最新の判断。"""
    keep = (basis.judgments_313.get("keep") or {}).get(task_id) or {}
    own = basis.owner_answers.get(task_id) or {}
    return json.dumps({"keep313": keep.get("fp") or "", "own": own}, sort_keys=True, ensure_ascii=False)


def recheck_on_for(answer: dict[str, str], t: dict, today: date) -> str:
    """本人回答の後、いつ再評価するか。日を変えた → その日。残す → 14日後。完了・削除 → タスクが消える。"""
    act = (answer or {}).get("action") or ""
    if act == "reschedule":
        du = due_of(t)
        return du.isoformat() if du else (today + timedelta(days=HOLD_AFTER_DEFER_DAYS)).isoformat()
    if act in ("defer", "keep"):
        return (today + timedelta(days=HOLD_AFTER_DEFER_DAYS)).isoformat()
    return ""


HINT_KEYS = {"note_count"}  # 読み方の手がかり。変化の判定には使わない（317 の受領の返しでも増えるため）


def _snap_id(snap: dict[str, str]) -> str:
    return _h(*[snap[k] for k in sorted(snap) if k not in HINT_KEYS])


def detect_change(task_id: str, snap: dict[str, str], basis: Basis) -> tuple[str, list[str]]:
    prev = ((basis.history.get("tasks") or {}).get(task_id) or {}).get("snapshot")
    if not prev:
        return "new", []
    if not isinstance(prev, dict):
        return "hold", ["前回の記録の形が想定外"]
    keys = [k for k in snap if k not in HINT_KEYS]
    changed = [k for k in keys if prev.get(k) != snap[k]]
    missing = [k for k in keys if k not in prev]
    if missing and len(missing) == len(keys):
        return "hold", ["前回の記録に比べる項目が無い"]
    return ("changed", changed) if changed else ("unchanged", [])


# ---------------------------------------------------------------------------
# 1-4 3分類
# ---------------------------------------------------------------------------


def rule_hits(rule: Rule, t: dict) -> bool:
    if rule.is_default:
        return False  # 既定は classify が「当たる語が無い時」にだけ使う
    raw = str(t.get("content") or "").lstrip()
    labels = {str(x) for x in (t.get("labels") or [])}
    tags = title_tags(t)
    text = clean_title(t) + " " + URL_RE.sub(" ", str(t.get("description") or ""))
    if rule.marks_any and any(raw.startswith(m) for m in rule.marks_any):
        return True
    if rule.labels_any and labels & set(rule.labels_any):
        return True
    if rule.tags_any and tags & set(rule.tags_any):
        return True
    if rule.title_any and any(w in text for w in rule.title_any):
        return True
    return False


def classify(t: dict, rules: list[Rule]) -> dict[str, Any]:
    """②（影響が大きい・お金・対外送信・削除・取り返せない・舵取り）か③の印が無ければ①。

    62_「聞く基準」（2026-11-27 松野さん）: 実務的・影響が小さい・戻せる・どちらでもよい物は AI で進める。
    既定の①は基準ファイルに採用済みの default 行がある時だけ。無い・読めない時は従来どおり②（安全側）。
    """
    hits = [r for r in rules if rule_hits(r, t)]
    by = lambda cat, st=None: [r for r in hits if r.category == cat and (st is None or r.status == st)]  # noqa: E731
    large = bool(by("large"))
    blockers2 = by("2")
    blockers3 = by("3")
    ok1 = by("1", "adopted")
    default1 = [r for r in rules if r.is_default and r.category == "1" and r.status == "adopted"]
    if blockers3 and not blockers2:
        cat, basis_rules, why = "3", blockers3, "本人の操作が要る手がかり"
    elif blockers2:
        cat, basis_rules, why = "2", blockers2 + blockers3, "松野さんの判断が要る（採用済み基準）"
    elif ok1:
        cat, basis_rules, why = "1", ok1, "AIが進めてよい印・確認のみ（採用済み基準）・止める印なし"
    elif default1:
        cat, basis_rules, why = "1", default1, "②③の印なし・実務的で影響が小さく戻せる（62_聞く基準）"
    else:
        cat, basis_rules, why = "2", [], "既定の①基準が読めないので②（安全側）"
    if cat == "2" and blockers3 and blockers2:
        why += "・本人操作の手がかりもあり"
    return {
        "category": cat,
        "reason": why,
        "rule_ids": [r.id for r in basis_rules],
        "applied_decision_ids": sorted({r.decision_id for r in basis_rules if r.status == "adopted"}),
        "hint_rule_ids": [r.id for r in basis_rules if r.status != "adopted"] + [r.id for r in by("large")],
        "large": large,
        "classified_by": "rule",
        "blocked_by_adopted_2": bool([r for r in blockers2 if r.status == "adopted"]),
    }


def apply_ai_answer(cls: dict[str, Any], ans: dict[str, Any] | None, snap_id: str) -> dict[str, Any]:
    """この実行の Claude Code が書いた分類で見直す。安全側（②③）へはいつでも、①へは採用済み②が無い時だけ。"""
    if not ans:
        return cls
    if str(ans.get("snapshot_id") or "") != snap_id:
        return {**cls, "ai_note": "AIの回答は前の内容に対するもの（無視）"}
    cat = str(ans.get("category") or "")
    reason = str(ans.get("reason") or "").strip()
    if cat not in ("1", "2", "3") or not reason:
        return {**cls, "ai_note": "AIの回答の形が想定外（無視）"}
    if cat == "1" and cls.get("blocked_by_adopted_2"):
        return {**cls, "ai_note": "AIは①案だが採用済み②基準に当たるので②のまま"}
    return {
        **cls,
        "rule_category": cls["category"],
        "category": cat,
        "reason": f"AI: {reason[:200]}",
        "classified_by": "ai(claude_code)",
        "large": bool(ans.get("large", cls.get("large"))),
        **({"ai_plan": str(ans.get("plan") or "")[:400]} if cat == "1" and ans.get("plan") else {}),
    }


# ① の「やる予定の内容」（自律実行は未実装。ここでは記録だけ。FlowForge node_run_a の範囲）
PLAN_DEFAULT = "題・説明・直近コメントから作業を決める（調査・資料確認・文面下書き・許可範囲のコード修正・テスト・PR 作成のどれか）"
PLAN_LIMITS = "1回90分・15件（①の作業は60分まで）の上限内。対外送信・削除・支払い・契約・マージ・デプロイ・他エージェントへの新規依頼はしない。Todoist は閉じない"


def planned_action(cls: dict[str, Any]) -> dict[str, Any]:
    plan = str(cls.get("ai_plan") or "").strip()
    return {
        "executed": False,
        "why_not": "① の自律実行はまだ動かさない（松野さんが可否を決める）",
        "plan": plan[:400] if plan else PLAN_DEFAULT,
        "plan_by": "ai(claude_code)" if plan else "default",
        "limits": PLAN_LIMITS,
    }


# ---------------------------------------------------------------------------
# 実行
# ---------------------------------------------------------------------------


@dataclass
class RunOptions:
    dry_run: bool = True
    max_tasks: int = MAX_TASKS
    max_minutes: int = MAX_MINUTES
    comment_cap: int = COMMENT_FETCH_CAP
    emit_packet: bool = False
    ai_answers: dict[str, Any] | None = None
    allow_313_window: bool = False
    owner_answers: str = "supabase"  # supabase（読めなければ安全停止）／skip（明示した時だけ）
    publish: bool = False  # ② を /313/bulk、③ を週次へ載せる（Supabase sync_meta への書き込み）
    send_slack: bool = False  # #consult 通知と #ai-hub 報告を実際に送る
    sb: Callable[..., Any] | None = None  # Supabase（テストで差し替え）
    poster: Callable[[str, str], bool] | None = None  # (channel, text) -> 送れたか
    write_comments: bool = False  # 【318】コメントを Todoist に追記する（既定オフ・本実行だけ）
    writer_factory: Callable[[str], Any] | None = None  # token -> コメントの書き口（テストで差し替え）
    trigger: str = "manual"  # manual／schedule（schedule は朝枠の担当が 318 の時だけ動く）
    t313_path: Path | None = None  # 313 0.5 の作業ファイル（既定 /tmp/t313_pending.json。テストで差し替え）
    execute_auto: bool = False  # ①自律実行（2-1・2-2）。既定オフ。材料出しと結果の取り込みだけ（AI は Claude Code が回す）
    work_results: list[dict[str, Any]] | None = None  # Claude Code が書いた work/results.json の results
    work_minutes: int = WORK_MAX_MINUTES  # ①の作業に新しく着手してよい時間の上限（分）
    detect_done: bool = False  # 済み検出（Gmail・Slack・GitHub の根拠探し。読むだけ）。CLI は既定オン
    done_sources: list[Any] | None = None  # 読み口（テストで差し替え。None なら既定の3つ）
    watch_ask_send: bool = False  # 手動の回でも DM を送る（試し送り1回だけ。定時の回は --send-slack で送る）
    watch_cfg_path: Path | None = None  # config/todoist_318_watch_ask.yaml（テストで差し替え）
    watch_deps: Any = None  # wa.Deps（テストで差し替え。None なら本物の口）
    slot_cfg_path: Path | None = None  # config/todoist_318_slot.yaml（テストで差し替え）


def new_run_id(now: datetime) -> str:
    return f"r318-{now.strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(2)}"


def build_report_draft(run: dict[str, Any]) -> str:
    c = run["counts"]
    sig = {"success": "🟢", "partial": "🟡", "failed": "🔴", "stopped": "⏸"}.get(run["result"], "")
    lines = [
        f"【報告案】{AGENT_ID} {AGENT_ROLE}・{'定時' if run.get('trigger') == 'schedule' else '手動'}",
        f"{sig} 判定: {run['result']}" + (f"（{run['stop_reason']}）" if run.get("stop_reason") else ""),
        f"候補 {c['candidates']}件 ／ 確認 {c['examined']}件 ／ 繰越 {c['carried_over']}件",
        f"変化なし {c['skipped_unchanged']}件 ／ 313で残す済 {c['skipped_kept_313']}件 ／ 保留 {c['held']}件",
        f"仕分け ①{c['cat1']} ②{c['cat2']} ③{c['cat3']}（大規模 {c['large']}）／回答取込 {c['answered']}件",
        f"/313/bulk 待ち {c['queued']}件（313で質問中 {c['asked_313']}）／週次へ {c['handoff']}件",
    ]
    if run.get("slot"):
        lines.append(ho.slot_report_line(run["slot"]))
    if run.get("colonel_stale"):
        lines.append(ho.stale_report_line(run["colonel_stale"]))
    if (run.get("flags") or {}).get("execute_auto"):
        lines.append(
            f"①自律 着手 {c.get('work_started', 0)}／やり切り {c.get('work_done', 0)}・途中 {c.get('work_partial', 0)}"
            f"／②へ {c.get('work_to2', 0)}・③へ {c.get('work_to3', 0)}・週次へ {c.get('work_weekly', 0)}"
        )
    if c.get("picked_old_stale") or c.get("picked_old_nodue"):
        lines.append(f"古い物 拾い 変化なし30日〜 {c.get('picked_old_stale', 0)}／期限なし古い {c.get('picked_old_nodue', 0)}")
    if run.get("done"):
        d = run["done"]
        lines.append(
            f"済み検出 確認 {c.get('done_checked', 0)}（うち②止まり {c.get('done_stuck_rechecked', 0)}）／済みらしい {c.get('done_likely', 0)}"
            + (f"／読めなかった読み口 {'・'.join(d['unavailable'])}" if d.get("unavailable") else "")
        )
    cmt = run.get("comments") or {}
    if cmt.get("enabled"):
        lines.append(
            f"【318】コメント 投稿 {cmt.get('posted', 0)}／同じ中身で省略 {cmt.get('same_as_last', 0) + cmt.get('already_there', 0)}"
            f"／照合待ち {cmt.get('unknown', 0)}／失敗 {cmt.get('failed', 0)}"
        )
    if run.get("watch_ask"):
        lines.append(wa.report_line(run["watch_ask"]))
    if run.get("errors"):
        lines.append(f"要確認 {len(run['errors'])}件（内部ログ参照）")
    return "\n".join(lines)


def _empty_counts() -> dict[str, int]:
    return {
        "active_tasks": 0,
        "candidates": 0,
        "examined": 0,
        "processed": 0,
        "skipped_unchanged": 0,
        "skipped_kept_313": 0,
        "held": 0,
        "carried_over": 0,
        "cat1": 0,
        "cat2": 0,
        "cat3": 0,
        "large": 0,
        "answered": 0,
        "rechecked": 0,
        "queued": 0,
        "asked_313": 0,
        "handoff": 0,
        "work_started": 0,
        "work_held": 0,
        "work_done": 0,
        "work_partial": 0,
        "work_to2": 0,
        "work_to3": 0,
        "work_weekly": 0,
        "work_discarded": 0,
        "picked_old_stale": 0,
        "picked_old_nodue": 0,
        "done_checked": 0,
        "done_likely": 0,
        "done_stuck_rechecked": 0,
        "watch_sent": 0,
        "watch_answered": 0,
        "watch_held": 0,
        "watch_closed": 0,
        "sweep_answered": 0,
        "sweep_gone": 0,
    }


def execute(
    paths: Paths,
    criteria_path: Path,
    env: dict[str, str],
    reader_factory: Callable[[str], Reader],
    opts: RunOptions,
    *,
    now_fn: Callable[[], datetime] = now_jst,
    clock: Callable[[], float] = time.monotonic,
    run_id: str | None = None,
) -> dict[str, Any]:
    started = now_fn()
    t0 = clock()
    run_id = run_id or new_run_id(started)
    run: dict[str, Any] = {
        "run_id": run_id,
        "agent_id": AGENT_ID,
        "phase": PHASE,
        "mode": "dry" if opts.dry_run else "live",
        "trigger": opts.trigger,
        "started_at": started.isoformat(timespec="seconds"),
        "limits": {"max_tasks": opts.max_tasks, "max_minutes": opts.max_minutes, "comment_cap": opts.comment_cap},
        "checks": {},
        "basis": {},
        "counts": _empty_counts(),
        "tasks": [],
        "errors": [],
        "result": "failed",
        "stop_reason": "",
        "writes": {"todoist": 0, "slack": 0, "supabase": 0},  # Todoist はコメントの追記だけ（--write-comments の時）
        "flags": {
            "publish": opts.publish and not opts.dry_run,
            "send_slack": opts.send_slack and not opts.dry_run,
            "write_comments": opts.write_comments and not opts.dry_run,
            "execute_auto": opts.execute_auto,  # dry-run でも材料出し・確認までは動く（成果物は作らない）
        },
    }
    lock_taken = False
    slot_taken = False
    packet: list[dict[str, Any]] = []
    reader: Reader | None = None
    hist_tasks: dict[str, Any] = {}
    active_by_id: dict[str, dict] = {}
    slot_by_id: dict[str, dict] = {}  # 枠の中だけ
    outside_ids: set[str] = set()  # 未完了だが枠の外（履歴は消さない）
    try:
        why = stop_switch_on(paths, env)  # 停止スイッチはロックより先に見る（ロックを残さない）
        if why:
            raise SafeStop("stop_switch", f"停止スイッチが有効（{why}）", result="stopped")
        if opts.trigger not in ("manual", "schedule"):
            raise SafeStop("trigger_unknown", f"起動の種類が想定外（{opts.trigger}）")
        # 朝枠（10:30）の排他: 定時起動は担当が 318 の時だけ。313 0.5 が使用中・動いている跡があれば始めない
        code, why = ms.check(paths.state_dir, AGENT_ID, scheduled=opts.trigger == "schedule", now=started,
                             t313_path=opts.t313_path)
        if code:
            raise SafeStop(f"morning_{code}", why, result="stopped" if code == "not_owner" else "failed")
        try:
            ms.acquire(paths.state_dir, AGENT_ID, run_id, now=started)
        except ms.SlotBusy as e:
            raise SafeStop("morning_busy", e.reason) from e
        slot_taken = True
        run["checks"]["morning_slot"] = "acquired"
        acquire_lock(paths, run_id)
        lock_taken = True
        run["checks"]["lock"] = "acquired"
        # 定時起動は担当が 318 と確かめた後なので、313 0.5 の時間帯の止めは外す（313 の作業ロック表は見る）
        reader, checks, user = preflight(
            paths, env, reader_factory, now=started,
            allow_313_window=opts.allow_313_window or opts.trigger == "schedule",
        )
        run["checks"].update(checks)
        user_id = str(user.get("id"))

        try:
            slot_cfg = sl.load_slot(opts.slot_cfg_path)
        except sl.SlotConfigError as e:
            raise SafeStop("slot_config", f"{e}。全件には戻さない") from e
        basis = load_basis(paths, criteria_path)
        run["basis"] = {
            "criteria_file": criteria_path.name,
            "adopted_decision_ids": basis.adopted_ids,
            "proposed_rule_ids": [r.id for r in basis.rules if r.status != "adopted"],
            "ignored_rules": basis.ignored_rules,
            "keep_313": len(basis.judgments_313.get("keep") or {}),
            "history_tasks": len(basis.history.get("tasks") or {}),
            "first_run": basis.first_run,
        }
        if opts.owner_answers == "skip":
            run["basis"]["owner_answers"] = "skipped（明示）"
        else:
            if opts.sb is None:
                raise SafeStop("owner_answers_unavailable", "本人回答（owner_decisions）の読み口が無い。--owner-answers skip を明示しない限り止める")
            try:
                basis.owner_answers = ho.fetch_owner_answers(opts.sb, started)
            except Exception as e:  # noqa: BLE001
                raise SafeStop("owner_answers_unreadable", f"本人回答が読めない（{type(e).__name__}）。回答なしとは扱わない") from e
            run["basis"]["owner_answers"] = len(basis.owner_answers)
        # ①自律実行の準備: 作業範囲（work_scope）と前回の材料。読めなければ ① は始めない（分類・ほかの処理は続ける）
        scope: dict[str, Any] | None = None
        old_packet: list[dict[str, Any]] = []
        new_items: list[dict[str, Any]] = []
        if opts.execute_auto:
            try:
                scope = wk.load_scope(criteria_path)
                old_packet = wk.read_packet(paths.work_packet)["items"]
                run["basis"]["work_scope"] = scope["decision_id"]
            except Exception as e:  # noqa: BLE001
                scope = None
                run["errors"].append({"where": "work_scope", "error": f"①自律実行の範囲・材料が読めない（{e}）。今回は始めない"})

        today = started.date()
        try:
            active = paginate(reader, "/tasks")
        except SafeStop:
            raise
        except urllib.error.HTTPError as e:  # noqa: PERF203
            raise SafeStop("read_failed", f"タスク一覧の読取に失敗（HTTP {e.code}）。0件扱いにしない") from e
        except Exception as e:  # noqa: BLE001
            raise SafeStop("read_failed", f"タスク一覧の読取に失敗（{type(e).__name__}）。0件扱いにしない") from e
        run["counts"]["active_tasks"] = len(active)
        children: dict[str, list[str]] = {}
        for t in active:
            if t.get("parent_id"):
                children.setdefault(str(t["parent_id"]), []).append(str(t.get("id")))
        hist_tasks = basis.history["tasks"]
        active_by_id = {str(t.get("id")): t for t in active}
        in_frame = sl.slot_tasks(active, slot_cfg)
        slot_by_id = {str(t.get("id")): t for t in in_frame}
        outside_ids = set(active_by_id) - set(slot_by_id)
        run["slot"] = {"enabled": slot_cfg["enabled"], "count": len(in_frame), "notice": 0}
        hide_labels = sl.marker_labels(slot_cfg)
        for tid in outside_ids:  # ① の結果待ちのまま枠を出た件は、戻った時に材料を出し直す印
            w = (hist_tasks.get(tid) or {}).get("work_318") or {}
            if w.get("state") == "awaiting_ai":
                hist_tasks[tid]["work_318"] = {**w, "state": "parked"}
        # 枠が効いている時は、期日・追加日・件数の上限（max_tasks・old_*_per_day）に関係なく、本人か未割当の全件を毎朝見る
        # （アイテム763）。見ても「変化なし・答え待ち・待ち期間中」なら作業・問い・コメントは重ねない（下の判定のまま）
        look_all = slot_cfg["enabled"]
        if look_all:
            mine = [t for t in in_frame if is_mine_open(t, user_id)]
            ranked = rank(mine, today, hist_tasks)
            old_picks: list[tuple[dict, str]] = []
            run["slot"].update(seen=0, other_assignee=len(in_frame) - len(mine), unseen_limit=0, unreadable=0)
        else:
            ranked = rank(candidate_filter(in_frame, user_id, today), today, hist_tasks)
            # 古い物を毎回拾う（期限今日以前の候補とは別枠。上限 max_tasks には数えず、時間・コメント読取の上限は守る）
            old_picks = pick_old(in_frame, user_id, today, hist_tasks, {str(t.get("id")) for t in ranked})
        run["counts"]["candidates"] = len(ranked)
        run["counts"]["picked_old_stale"] = sum(1 for _, k in old_picks if k == "old_stale")
        run["counts"]["picked_old_nodue"] = sum(1 for _, k in old_picks if k == "old_nodue")
        picked_ids = {str(t.get("id")) for t, _ in old_picks}
        work_list: list[tuple[dict, str]] = [(t, "") for t in ranked if str(t.get("id")) not in picked_ids] + old_picks
        checked_changed: set[str] = set()  # 今回、変化があって見直した件（済み検出の対象）
        looked_ids: set[str] = set()  # 枠で見た件（済み検出は 7 日ごと）
        capped = False

        known_comments = {}
        comment_reads = 0
        for pos, (t, pick) in enumerate(work_list, 1):
            tid = str(t.get("id"))
            elapsed_min = (clock() - t0) / 60.0
            prev = (hist_tasks.get(tid) or {}).get("snapshot")
            nc = note_count_of(t)
            # コメント数が前回と同じ → コメントは読まない（API を減らし、上限で下の段が後回しになるのを防ぐ）
            count_only = bool(isinstance(prev, dict) and nc and prev.get("note_count") == nc and prev.get("comments"))
            kept = jd313.is_kept(basis.judgments_313, tid, jd313.fingerprint(t))
            if look_all:
                over_time = elapsed_min >= opts.max_minutes
                if over_time or (not kept and not count_only and comment_reads >= opts.comment_cap):
                    run["counts"]["carried_over"] += 1
                    run["slot"]["unseen_limit"] += 1  # 黙って飛ばさず報告に出す
                    if over_time:
                        run["stop_reason"] = f"時間上限 {opts.max_minutes} 分（安全な区切りで止めた）"
                    continue
            elif not pick:
                if capped:
                    run["counts"]["carried_over"] += 1
                    continue
                if run["counts"]["processed"] >= opts.max_tasks or comment_reads >= opts.comment_cap:
                    capped = True
                    run["counts"]["carried_over"] += 1
                    continue
                if elapsed_min >= opts.max_minutes:
                    capped = True
                    run["counts"]["carried_over"] += 1
                    run["stop_reason"] = f"時間上限 {opts.max_minutes} 分（安全な区切りで止めた）"
                    continue
            elif elapsed_min >= opts.max_minutes or comment_reads >= opts.comment_cap:
                continue  # 古い物の拾いは次回へ（巡回順なので偏らない）
            entry: dict[str, Any] = {
                "task_id": tid,
                "rank": pos,
                **({"pick": pick} if pick else {}),
                "rank_key": list(rank_key(t, today, hist_tasks)[:3]),
                "processed_at": now_fn().isoformat(timespec="seconds"),
            }
            run["counts"]["examined"] += 1
            # 313 で本人が「残す」と答え、内容が変わっていない → 本人の確定判断を尊重して触らない
            if kept:
                looked_ids.add(tid)
                entry.update(status="skip_kept_313", skip_reason="313で本人が「残す」と回答・内容の変化なし")
                entry["next_recheck"] = NEXT_RECHECK
                run["counts"]["skipped_kept_313"] += 1
                run["tasks"].append(entry)
                _touch_history(hist_tasks, tid, run_id, started, None)
                continue
            comments: list[dict] | None = None
            if count_only:
                entry["comments_checked"] = "count_only"
            try:
                if "comments_checked" not in entry:
                    comment_reads += 1
                    comments = paginate(reader, f"/comments?task_id={urllib.parse.quote(tid)}", limit=100)
                    known_comments[tid] = comments
                    entry["comments_checked"] = "read"
            except Exception as e:  # noqa: BLE001
                code = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
                entry.update(status="hold", skip_reason=f"コメントが読めず判断不能（{code}）。推測で処理済みにしない")
                entry["next_recheck"] = "次回の実行で読み直す"
                run["counts"]["held"] += 1
                if look_all:
                    run["slot"]["unreadable"] += 1
                run["errors"].append({"task_id": tid, "where": "comments", "error": code})
                run["tasks"].append(entry)
                continue
            looked_ids.add(tid)
            snap = snapshot(
                t, comments, children, owner_answer_sig(tid, basis),
                comments_hash=str((prev or {}).get("comments") or "") if comments is None else "",
                ignore_labels=hide_labels,
            )
            snap_id = _snap_id(snap)
            status, changed = detect_change(tid, snap, basis)
            if pick == "old_stale":
                hist_tasks.setdefault(tid, {})["last_old_pick"] = today.isoformat()  # 読めた時だけ記録（拾い直しを避ける）
            row = hist_tasks.get(tid) or {}
            if status == "changed" and "owner_answer" in changed and basis.owner_answers.get(tid):
                status = "answered"  # 新しい本人回答。一緒に変わった期限などは回答の反映とみなし、すぐ聞き直さない
            elif status == "new" and basis.owner_answers.get(tid):
                rc0 = recheck_on_for(basis.owner_answers[tid], t, today)
                if rc0 and rc0 > today.isoformat():
                    status = "answered"  # 初めて見る件でも、最近の本人回答の待ち期間中なら聞かない
            elif status == "unchanged" and row.get("recheck_on") and today.isoformat() >= str(row["recheck_on"]):
                status, changed = "recheck", ["recheck_on"]
            elif (status == "unchanged" and pick == "old_stale"
                  and not (row.get("recheck_on") and today.isoformat() < str(row["recheck_on"]))):
                # 件590: 30日以上動きの無い期日ありの物は「変化なし」で飛ばさず、1日 old_stale_per_day 件まで分類し直す。
                # 拾い直しは old_cooldown_days 日あける（pick_old）。本人の「残す」回答中・待ち期間中は上の分岐で別扱い
                status, changed = "recheck", ["old_pick"]
            elif status == "unchanged" and scope is not None and (row.get("work_318") or {}).get("state") == "parked":
                status, changed = "recheck", ["slot_return"]
            entry["status"] = status
            entry["snapshot_id"] = snap_id
            if status == "answered":
                ans = basis.owner_answers[tid]
                rc = recheck_on_for(ans, t, today)
                entry.update(
                    answer={"action": ans.get("action"), "decided_at": ans.get("decided_at"), "decision_id": ans.get("decision_id")},
                    skip_reason="本人回答を判断履歴へ取り込み（今回は聞き直さない）",
                    next_recheck=(f"{rc} に再評価" if rc else "") + ("・" if rc else "") + NEXT_RECHECK,
                )
                run["counts"]["answered"] += 1
                run["tasks"].append(entry)
                _touch_history(hist_tasks, tid, run_id, started, {"snapshot": snap})
                hist_tasks[tid].update(queue_state="answered", owner_answer=ans, recheck_on=rc)
                continue
            if status == "recheck":
                run["counts"]["rechecked"] += 1
            if status == "unchanged":
                entry["skip_reason"] = "前回から変化なし（分類・実行・再質問・コメントを省略）"
                entry["next_recheck"] = NEXT_RECHECK
                run["counts"]["skipped_unchanged"] += 1
                run["tasks"].append(entry)
                _touch_history(hist_tasks, tid, run_id, started, {"snapshot": snap})
                continue
            if status == "hold":
                entry["skip_reason"] = "変化の有無を判断できない: " + "・".join(changed)
                entry["next_recheck"] = "記録を確かめてから再評価"
                run["counts"]["held"] += 1
                run["tasks"].append(entry)
                continue
            entry["changed_fields"] = changed
            checked_changed.add(tid)
            cls = classify(t, basis.rules)
            cls = apply_ai_answer(cls, (opts.ai_answers or {}).get(tid), snap_id)
            cls.pop("blocked_by_adopted_2", None)
            work_decision = ""
            if scope is not None and cls["category"] == "1":
                # 2-2 始める前の確認（停止スイッチ・時間上限・承認待ち・承認が要る語・本人操作・大規模）
                elapsed = (clock() - t0) / 60.0
                stop_now = stop_switch_on(paths, env) or (f"①の作業時間の上限 {opts.work_minutes} 分" if elapsed >= opts.work_minutes else "")
                if not stop_now and run["counts"]["work_started"] >= opts.max_tasks:
                    stop_now = f"着手は 1 回 {opts.max_tasks} 件まで"
                text = clean_title(t) + " " + URL_RE.sub(" ", str(t.get("description") or ""))
                work_decision, work_why = wk.precheck(
                    text, scope=scope, large=bool(cls.get("large")),
                    owner_op_hit=any(r.category == "3" and rule_hits(r, t) for r in basis.rules),
                    approval_wait=_approval_waiting(row, basis.owner_answers.get(tid)),
                    stop_reason=stop_now,
                )
                if work_decision in ("to2", "to3"):
                    cls = {**cls, "category": work_decision[-1], "moved_from": "1", "reason": work_why}
                    run["counts"][f"work_{work_decision}"] += 1
                elif work_decision == "weekly":
                    run["counts"]["work_weekly"] += 1
                elif work_decision == "hold":
                    run["counts"]["work_held"] += 1
                entry["work"] = {"decision": work_decision, "why": work_why}
            entry.update(cls)
            entry["proposal"] = PROPOSAL_TEXT[cls["category"]]
            if cls.get("large"):
                entry["proposal"] += "／大規模: 既存タスクのまま週次へ（区分だけ記録）"
            if cls["category"] == "1":
                entry["planned_action"] = planned_action(cls)
            entry.pop("ai_plan", None)
            entry["next_recheck"] = NEXT_RECHECK
            run["counts"]["processed"] += 1
            run["counts"][f"cat{cls['category']}"] += 1
            run["counts"]["large"] += int(bool(cls.get("large")))
            run["tasks"].append(entry)
            _touch_history(hist_tasks, tid, run_id, started, {"snapshot": snap, "category": cls["category"]})
            if cls["category"] == "2" and hist_tasks[tid].get("queue_state") != "pending":
                hist_tasks[tid]["pending_since"] = started.isoformat(timespec="seconds")  # 答え待ちの古い順（DM）に使う
            hist_tasks[tid].update(
                queue_state="pending" if cls["category"] == "2" else None,
                last_reason=str(cls.get("reason") or "")[:200],
                last_large=bool(cls.get("large")),
                recheck_on="",
            )
            if (hist_tasks[tid].get("work_318") or {}).get("state") == "parked" and (
                    cls["category"] != "1" or work_decision not in ("", "hold")):
                hist_tasks[tid].pop("work_318")
            if work_decision == "weekly":
                hist_tasks[tid]["work_318"] = {"state": "weekly", "at": started.isoformat(timespec="seconds"), "run_id": run_id}
            if work_decision == "start":
                # 2-1 の材料を出す（作業そのものはこの実行の Claude Code が行い、--work-results で取り込む）
                try:
                    cs = comments if comments is not None else paginate(reader, f"/comments?task_id={urllib.parse.quote(tid)}", limit=100)
                except Exception as e:  # noqa: BLE001
                    cs = None
                    entry["work"].update(decision="hold", why=f"材料のコメントが読めない（{type(e).__name__}）。今回は着手しない")
                    run["counts"]["work_held"] += 1
                if cs is not None:
                    wid = wk.new_work_id(started)
                    new_items.append(wk.packet_item(t, cs, snap_id, entry["planned_action"], scope, work_id=wid, run_id=run_id, now=started))
                    entry["work"].update(state="awaiting_ai", work_id=wid)
                    entry["proposal"] = "①自律実行: 作業の材料を出した（この実行の Claude Code の結果待ち・調査／資料確認／文面下書きまで。Todoist は閉じない）"
                    run["counts"]["work_started"] += 1
                    hist_tasks[tid]["work_318"] = {"state": "awaiting_ai", "work_id": wid, "snapshot_id": snap_id,
                                                   "at": started.isoformat(timespec="seconds"), "run_id": run_id}
            if opts.emit_packet:
                if comments is None:
                    try:
                        comments = paginate(reader, f"/comments?task_id={urllib.parse.quote(tid)}", limit=100)
                    except Exception:  # noqa: BLE001
                        comments = []
                packet.append(_packet_row(t, comments, snap_id, cls))

        if look_all:
            run["slot"]["seen"] = len(looked_ids)
        stale_items, run["colonel_stale"] = colonel_stale(
            active, user_id, basis, reader, known_comments, opts.comment_cap - comment_reads,
            lambda: (clock() - t0) / 60 < opts.max_minutes, started,
        )
        if opts.detect_done:
            _run_done_detection(run, paths, opts, env, hist_tasks, slot_by_id, checked_changed,
                                # 回答待ちで止まっている物は「止まっている物」として当てる（数を分けるため）
                                looked_ids - set(dn.stuck_owner_ids(hist_tasks, looked_ids)) if look_all
                                else {str(t.get("id")) for t, k in old_picks}, started,
                                reader=reader, known_comments=known_comments)
        if scope is not None:
            _run_work(run, paths, opts, env, reader, basis, hist_tasks, slot_by_id, children, scope,
                      old_packet, new_items, started, lambda: (clock() - t0) / 60.0,
                      outside_ids=outside_ids, hide_labels=hide_labels)
        _run_watch_ask(run, paths, opts, env, reader, basis, hist_tasks, active_by_id, started, slot_cfg, set(slot_by_id))
        _route_and_notify(run, paths, opts, hist_tasks, active_by_id, slot_by_id, started)
        _run_slot_notice(run, paths, opts, active, user_id, slot_cfg, started)
        # 【318】コメントの下書き（変化があって分類した件だけ）。書くのは内部ログを保存した後・--write-comments の時だけ
        # ① の作業を始めた件（結果待ち）は、結果を取り込んだ回にだけコメントする
        for e in run["tasks"]:
            if (e.get("category") and e.get("status") != "work_result" and not e.get("done_likely")
                    and (e.get("work") or {}).get("state") != "awaiting_ai"):
                e["comment_draft"] = cm.format_comment(e, run_id, published=bool(run.get("published")))
        run["result"] = "partial" if run["errors"] else "success"
    except SafeStop as s:
        run["result"] = s.result
        run["stop_reason"] = s.reason
        run["stop_code"] = s.code  # 失敗・停止の回は履歴を書かない（下の保存で result を見る）
    finally:
        run["finished_at"] = now_fn().isoformat(timespec="seconds")
        run["report_draft"] = build_report_draft(run)

        def save_hist() -> None:
            hist_doc = {"version": 1, "updated_at": now_fn().isoformat(timespec="seconds"), "last_run_id": run_id, "tasks": hist_tasks}
            atomic_write_json(paths.history, hist_doc)

        # 保存（失敗は正常完了にしない）
        try:
            if run["result"] in ("success", "partial") and not opts.dry_run:
                atomic_write_json(paths.root / "colonel_stale.json", {"run_id": run_id, **run["colonel_stale"], "items": stale_items})
                save_hist()
            if opts.emit_packet and packet:
                atomic_write_json(paths.packet, {"run_id": run_id, "note": _PACKET_NOTE, "tasks": packet})
            run["hub_report_draft"] = ho.hub_report_text(run)
            _save_draft(paths, run_id, "hub", run["hub_report_draft"])
            atomic_write_json(paths.runs / f"{run_id}.json", run)
            run["saved"] = True
        except Exception as e:  # noqa: BLE001
            run["saved"] = False
            run["result"] = "failed"
            run["stop_reason"] = (run.get("stop_reason") or "") + f"／内部ログの保存に失敗（{type(e).__name__}）"
        # 【318】コメント（node_comment）: 内部ログと判断履歴を保存できた本実行で、--write-comments の時だけ
        if opts.write_comments:
            if opts.dry_run:
                run["comments"] = {"enabled": False, "why": "dry-run では書かない"}
            elif not run.get("saved") or run["result"] not in ("success", "partial") or reader is None:
                run["comments"] = {"enabled": False, "why": "内部ログの保存・本実行の成功が先（今回は書かない）"}
            else:
                _run_comments(run, opts, env, reader, hist_tasks, set(slot_by_id), save_hist, now_fn(), outside_ids)
                if run["errors"] and run["result"] == "success":
                    run["result"] = "partial"
                run["report_draft"] = build_report_draft(run)
                run["hub_report_draft"] = ho.hub_report_text(run)
                try:
                    _save_draft(paths, run_id, "hub", run["hub_report_draft"])
                    atomic_write_json(paths.runs / f"{run_id}.json", run)
                except Exception as e:  # noqa: BLE001
                    run["saved"] = False
                    run["result"] = "failed"
                    run["stop_reason"] = (run.get("stop_reason") or "") + f"／コメント後の内部ログ保存に失敗（{type(e).__name__}）"
        if opts.send_slack and not opts.dry_run and run["result"] == "failed":
            poster = opts.poster or _post_default
            reason = " ".join(run["stop_reason"].splitlines()) or "実行異常"
            try:
                sent = poster("ops", f"【300 ラス隊長】🔴318 Todoist消化係 停止｜{reason}｜次回10:30に再試行\n判定: 🔴 処理失敗")
            except Exception:
                sent = False
            run.setdefault("notify", {})["ops_sent"] = sent
            run["writes"]["slack"] += int(sent)
            try:
                atomic_write_json(paths.runs / f"{run_id}.json", run)
            except OSError:
                pass  # runner が当該 run の記録を確認して補完する
        # 終了報告（#ai-hub）は内部ログを保存できた後だけ。313 は #report なので重ならない
        if opts.send_slack and not opts.dry_run and run.get("saved") and run["result"] != "stopped":
            poster = opts.poster or _post_default
            try:
                ok = poster("hub", run["hub_report_draft"])
            except Exception:  # noqa: BLE001
                ok = False
            run.setdefault("notify", {})["hub_sent"] = ok
            if ok:
                run["writes"]["slack"] += 1
            try:
                atomic_write_json(paths.runs / f"{run_id}.json", run)
            except Exception:  # noqa: BLE001
                pass
        if lock_taken:
            release_lock(paths, run_id)
        if slot_taken:
            ms.release(paths.state_dir, run_id)
    return run


def _approval_waiting(row: dict[str, Any], answer: dict[str, Any] | None) -> bool:
    """②へ移した件（承認待ち）か。本人の回答がその後に来ていれば待ちは解けている。"""
    w = (row or {}).get("work_318") or {}
    if w.get("state") != "approval_wait":
        return False
    if not answer:
        return True
    try:
        return datetime.fromisoformat(str(answer.get("decided_at") or "").replace("Z", "+00:00")) <= datetime.fromisoformat(str(w.get("at")))
    except ValueError:
        return True  # 比べられない時は待ちのまま（自動で再実行しない側）


def _run_work(
    run: dict[str, Any], paths: Paths, opts: RunOptions, env: dict[str, str], reader: Reader, basis: Basis,
    hist_tasks: dict[str, Any], active_by_id: dict[str, dict], children: dict[str, list[str]], scope: dict[str, Any],
    old_packet: list[dict[str, Any]], new_items: list[dict[str, Any]], started: datetime, elapsed_min: Callable[[], float],
    *, outside_ids: set[str], hide_labels: set[str],
) -> None:
    """2-1 の結果の取り込み（2-2 の確認つき）と、材料（packet）の書き出し。Todoist には触らない。"""
    run_id = run["run_id"]
    at = started.isoformat(timespec="seconds")
    resolved: set[str] = set()  # dry-run では材料から外さない（本実行で取り込めるように）
    work_log: dict[str, Any] = {"packet_in": len(old_packet), "results_in": len(opts.work_results or [])}

    def current_snap(tid: str) -> str | None:
        t = active_by_id.get(tid)
        if not t:
            return None
        cs = paginate(reader, f"/comments?task_id={urllib.parse.quote(tid)}", limit=100)
        return _snap_id(snapshot(t, cs, children, owner_answer_sig(tid, basis), ignore_labels=hide_labels))

    def stop_check() -> str:
        why = stop_switch_on(paths, env)
        if why:
            return f"停止スイッチ（{why}）"
        return f"①の作業時間の上限 {opts.work_minutes} 分" if elapsed_min() >= opts.work_minutes else ""

    # 枠の外の材料は渡さない・その結果は取り込まない（枠に戻ったら出し直す）
    old_packet = [x for x in old_packet if str(x.get("task_id")) not in outside_ids]
    results = [r for r in (opts.work_results or []) if not (isinstance(r, dict) and str(r.get("task_id")) in outside_ids)]
    if opts.work_results:
        outs, stopped = wk.import_results(
            results, old_packet, scope=scope, current_snap=current_snap, work_dir=paths.work,
            run_id=run_id, now=started, dry_run=opts.dry_run, stop_check=stop_check,
        )
        outs += [{"task_id": str(r.get("task_id")), "work_id": str(r.get("work_id") or ""), "outcome": "discarded",
                  "reason": "枠の外になった（取り込まない）"}
                 for r in opts.work_results if isinstance(r, dict) and str(r.get("task_id")) in outside_ids]
        if stopped:
            work_log["stopped"] = stopped + "。残りの結果は取り込まず材料に残した（中断点）"
            run["stop_reason"] = run.get("stop_reason") or work_log["stopped"]
        packet_by_work = {item["work_id"]: item for item in old_packet if "work_id" in item}
        for r in outs:
            tid, oc = r.get("task_id", ""), r.get("outcome")
            if oc in ("done", "partial", "to2", "to3", "discarded", "invalid") and not opts.dry_run:
                resolved.add(str(r.get("work_id")))
            if oc in ("invalid", "unverified", "save_failed"):
                run["errors"].append({"task_id": tid, "where": "work_import", "error": r.get("reason")})
            if oc == "discarded":
                run["counts"]["work_discarded"] += 1
            if oc not in ("done", "partial", "to2", "to3"):
                continue
            run["counts"]["work_" + oc] += 1
            row = hist_tasks.setdefault(tid, {})
            w = {"state": oc, "work_id": r.get("work_id"), "at": at, "run_id": run_id, "summary": r.get("summary", "")[:200]}
            if oc in ("done", "partial"):
                w.update(remaining=r.get("remaining", "")[:200], artifacts=r.get("artifact_names") or [], saved_dir=r.get("saved_dir"))
                cat = "1"
            elif oc == "to2":
                w.update(state="approval_wait", operations=r.get("operations") or [])
                row.update(last_category="2", queue_state="pending", last_reason=str(r.get("reason") or "")[:200])
                cat = "2"
            else:
                row.update(last_category="3", queue_state=None, last_reason=str(r.get("reason") or "")[:200])
                cat = "3"
            row["work_318"] = w
            if oc == "done" and not opts.dry_run:
                wk.observe_done_comment(r, packet_by_work.get(r.get("work_id"), {}), paths.work)
            run["tasks"].append({
                "task_id": tid, "status": "work_result", "category": cat, "work": r,
                "processed_at": at, "comment_draft": wk.format_work_comment(r, run_id, cm.PREFIX, cm.ID_LABEL),
            })
        work_log["results"] = outs
    merged = wk.merge_packet(old_packet, new_items, resolved=resolved, active_ids=set(active_by_id), now=started)
    try:
        atomic_write_json(paths.work_packet, {"run_id": run_id, "note": wk.PACKET_NOTE, "items": merged})
        work_log["packet_out"] = len(merged)
    except Exception as e:  # noqa: BLE001
        run["errors"].append({"where": "work_packet", "error": f"作業の材料を保存できない（{type(e).__name__}）"})
    run["work"] = work_log


def _run_done_detection(
    run: dict[str, Any], paths: Paths, opts: RunOptions, env: dict[str, str], hist_tasks: dict[str, Any],
    active_by_id: dict[str, dict], changed_ids: set[str], pick_ids: set[str], started: datetime,
    *, reader: Reader, known_comments: dict[str, list[dict]],
) -> None:
    """済み検出（件119の5）。対象: 今回見直した件・古い物の拾い（枠が効いている時は枠で見た件）・② で回答がなく止まっている物。
    変化の無い物は 7 日ごと。

    根拠があれば判断履歴 done_check に残し、【318】済みらしい コメントの下書きを付ける（書くのは --write-comments の時だけ）。
    Todoist は閉じない。読み口が使えなかった時は「根拠なし」にせず done_sources に理由を残す。
    """
    today = started.date().isoformat()
    targets: dict[str, str] = {}  # task_id -> 理由
    for tid in changed_ids | pick_ids:
        if tid in active_by_id:
            targets[tid] = "changed" if tid in changed_ids else "old_pick"
    for tid in dn.stuck_owner_ids(hist_tasks, set(active_by_id)):
        targets.setdefault(tid, "stuck_owner")
    targets = {t: why for t, why in targets.items()
               if dn.due_for_check(hist_tasks.get(t) or {}, today, changed=why == "changed" and t in changed_ids)}
    sources = opts.done_sources if opts.done_sources is not None else dn.default_sources(env, REPO)
    docs, unavailable = dn.load_docs(sources, started) if targets else ([], {})
    run["done"] = {"targets": len(targets), "docs": len(docs), "unavailable": unavailable}
    if targets and len(unavailable) == len(sources):
        # 全部の読み口が使えなかった → 「根拠なし」として履歴に書かない（次回また当てる）
        run["errors"].append({"where": "done_detect", "error": "済み検出の読み口が全部使えなかった（" + "・".join(unavailable) + "）"})
        return
    by_tid = {str(e.get("task_id")): e for e in run["tasks"] if e.get("category")}
    for tid, why in targets.items():
        t = active_by_id[tid]
        row = hist_tasks.setdefault(tid, {})
        title = str(t.get("content") or "")
        cs: list[dict] = []
        since = dn.evidence_since(t, [])  # 作成日時より後だけ
        ev = dn.find_evidence(title, docs, since=since) if since else []
        if ev:  # 当たった時だけコメントを読み、人か他のボットの最後のコメントより後の根拠に絞る
            try:
                if tid in known_comments:
                    cs = known_comments[tid]
                elif note_count_of(t) != "0":
                    cs = paginate(reader, f"/comments?task_id={urllib.parse.quote(tid)}", limit=100)
            except Exception as e:  # noqa: BLE001
                run["errors"].append({"task_id": tid, "where": "done_comments", "error": type(e).__name__})
                continue  # 確かめられないので記録を書き換えず、次の回で当て直す
            since = dn.evidence_since(t, cs)
            ev = dn.find_evidence(title, docs, since=since) if since else []
        prev = row.get("done_check") or {}
        dc: dict[str, Any] = {"checked_on": today, "likely": bool(ev), "evidence": ev, "why": why, "rule": dn.RULE,
                              "found_on": (prev.get("found_on") if prev.get("likely") and ev else today) if ev else ""}
        row["done_check"] = dc
        run["counts"]["done_checked"] += 1
        run["counts"]["done_stuck_rechecked"] += int(why == "stuck_owner")
        if not ev:
            continue
        run["counts"]["done_likely"] += 1
        if dn.already_marked(cs, ev):
            continue  # 同じ根拠はもう書いてある
        body = dn.format_done_comment(ev, run["run_id"], cm.ID_LABEL, cm.PREFIX)
        if tid in by_tid:
            by_tid[tid]["comment_draft"] = body  # 同じ件の分類コメントは、済みらしい印に置き換える（コメントは1回に1つ）
            by_tid[tid]["done_likely"] = True
        else:
            run["tasks"].append({"task_id": tid, "status": "done_likely", "category": str(row.get("last_category") or "2"),
                                 "done_likely": True, "processed_at": started.isoformat(timespec="seconds"),
                                 "evidence": ev, "comment_draft": body})
    if not opts.dry_run:
        try:
            dn.write_list(paths.root, hist_tasks, active_by_id, started)
        except Exception as e:  # noqa: BLE001
            run["errors"].append({"where": "done_list", "error": f"済みらしい一覧を保存できない（{type(e).__name__}）"})


def _run_comments(
    run: dict[str, Any], opts: RunOptions, env: dict[str, str], reader: Reader, hist_tasks: dict[str, Any],
    active_ids: set[str], save_hist: Callable[[], None], now: datetime, outside_ids: set[str],
) -> None:
    tok = (env.get("TODOIST_API_TOKEN_OWNER") or "").strip()
    writer = (opts.writer_factory or cm.TodoistCommentWriter)(tok)
    try:
        cm.write_comments(run, hist_tasks, active_ids, lambda p: paginate(reader, p, limit=100), writer, save_hist, now,
                          parked_ids=outside_ids)
    except Exception as e:  # noqa: BLE001
        run["errors"].append({"where": "comment", "error": f"コメント処理で想定外の失敗（{type(e).__name__}）"})


# Slack 表示名（項目48の方針）。#consult・#ai-hub 共通。
SLACK_USERNAME = "300 ラス隊長"


def _post_default(channel: str, text: str) -> bool:
    """既存の Webhook 投稿（jarvis_slack_webhook_post.py）。--send-slack の時だけ呼ばれる。"""
    import subprocess  # noqa: PLC0415

    r = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "jarvis_slack_webhook_post.py"), "--channel", channel, "--text", text, "--no-fb-footer",
         "--username", SLACK_USERNAME, "--agent", "318", *(["--signal", "off"] if channel == "ops" else [])],
        capture_output=True, text=True, timeout=60,
    )
    return r.returncode == 0


def _asked_by_313(paths: Paths, started: datetime) -> set[str] | None:
    asked = ho.asked_by_313(paths.cleanup_313, started)
    weekly = ho.asked_by_313_weekly(paths.weekly_313, started)  # 313 週の整理（金曜）が載せた件
    return None if (asked is None or weekly is None) else (asked | weekly)


def _watch_deps(cfg: dict[str, Any], opts: RunOptions, env: dict[str, str], reader: Reader, live: bool,
                paths: Paths, run_id: str, now: datetime, errors: list[dict[str, Any]]) -> Any:
    """本物の口。live でない時は Slack・書き込みの口を作らない（題を伏せた下書きのために projects だけ読む）。"""
    deps = wa.Deps(sb=opts.sb)
    try:
        deps.projects = {str(p.get("id")): str(p.get("name") or "") for p in paginate(reader, "/projects")}
    except Exception:  # noqa: BLE001
        deps.projects = {}
    deps.sign = lambda *a: "https://example.invalid/下見（送る時に署名）"  # 下見のカード用
    # 聞く前の確認（【質問予定】）は下見でも読む
    deps.task_comments = lambda tid: paginate(reader, f"/comments?task_id={urllib.parse.quote(tid)}", limit=100)
    if not live:
        return deps
    import jarvis_todoist_313_weekly as w313  # noqa: PLC0415

    if cfg["transport"] == "slack_api":
        deps.dm = wa.SlackDM((env.get(cfg["token_env"]) or "").strip(), cfg["dm_user"])
    else:
        import watch_ask_lib as wal  # noqa: PLC0415

        deps.sign = lambda ask_id, bot, item, choice, label: wal.button_url(ask_id, bot, item, choice, label, env=env)
        try:
            deps.picks = wal.Picks(env)
        except Exception as e:  # noqa: BLE001
            errors.append({"where": "watch_picks", "error": f"答えの表に届かない（{e}）"})
    tok = (env.get("TODOIST_API_TOKEN_OWNER") or "").strip()
    deps.comment = cm.TodoistCommentWriter(tok).post_comment
    deps.ledger_lookup = ao.ask_ledger_lookup
    gh = w313._github_token()
    deps.resolve_links = lambda keys: w313.resolve_links(keys, gh_token=gh, fetch_task=lambda k: reader.get(f"/tasks/{urllib.parse.quote(k)}"))
    try:
        deps.w313_cfg = w313.load_config()
    except Exception as e:  # noqa: BLE001
        errors.append({"where": "watch_precheck", "error": f"313 の済みの基準が読めないので照合しない（{e}）"})
    state_313 = paths.state_dir / "todoist_313_weekly.json"

    def close_done(tid: str, comment: str) -> None:
        # 313 週の整理の A と同じ: 根拠コメント → 完了。313 の戻せる一覧に足す（--undo で7日戻せる）
        w313.todoist("POST", "/comments", {"task_id": tid, "content": comment})
        w313.todoist("POST", f"/tasks/{tid}/close", {})
        st = w313.load_state(state_313)
        st["closed"].append({"task_id": tid, "closed_at": now.isoformat(timespec="seconds"), "run_id": run_id, "kind": "318_watch_precheck",
                             "undo_until": (now + timedelta(days=(deps.w313_cfg or {}).get("undo_days", 7))).isoformat(timespec="seconds")})
        w313.save_state(st, state_313)

    deps.close_done = close_done
    return deps


def _run_watch_ask(
    run: dict[str, Any], paths: Paths, opts: RunOptions, env: dict[str, str], reader: Reader, basis: Basis,
    hist_tasks: dict[str, Any], active_by_id: dict[str, dict], started: datetime,
    slot_cfg: dict[str, Any], slot_ids: set[str],
) -> None:
    """答え待ちの読み戻しの直し（毎回）と、1日3件の番号選択 DM（live の時だけ送る）。"""
    res = wa.empty_result("preview")
    res["sweep"] = wa.sweep_answers(hist_tasks, active_by_id, basis.owner_answers, started.date())
    run["counts"]["sweep_answered"] = res["sweep"]["answered"]
    run["counts"]["sweep_gone"] = res["sweep"]["gone"]
    run["watch_ask"] = res
    try:
        cfg = wa.load_config(opts.watch_cfg_path or wa.CONFIG_PATH)
    except wa.ConfigError as e:
        res.update(mode="off", why_off=f"設定が読めない（{e}）")
        run["errors"].append({"where": "watch_config", "error": res["why_off"]})
        return
    if not cfg["enabled"]:
        res.update(mode="off", why_off="設定で止めている（enabled: false）")
        return
    live = not opts.dry_run and opts.send_slack and (opts.trigger == "schedule" or opts.watch_ask_send)
    asked = _asked_by_313(paths, started)
    if asked is None:
        live = False
        res["why_off"] = "313 の質問状況が読めないので送らない（二重質問を避ける）"
        asked = set()
    deps = opts.watch_deps if opts.watch_deps is not None else _watch_deps(
        cfg, opts, env, reader, live, paths, run["run_id"], started, res["errors"])
    deps.slot = slot_cfg
    if cfg["transport"] == "orca_bot":
        _run_watch_orca_bot(run, res, cfg, deps, paths, hist_tasks, active_by_id, asked, started, live, slot_ids)
        return
    if live:
        try:
            missing = wa.NEED_SCOPES - deps.dm.scopes()
        except Exception as e:  # noqa: BLE001
            missing = {f"確かめられない（{type(e).__name__}）"}
        if missing:
            live = False
            # 設定の不足（松野さんの一度の設定待ち）。毎朝 #ops を鳴らさないよう errors には入れず、#ai-hub の報告に1行出す
            res["why_off"] = "Slack アプリの権限が足りない（" + "・".join(sorted(missing)) + "）。返事を読めないので送らない"
    res["mode"] = "live" if live else "preview"
    state_path = paths.root / wa.STATE_NAME
    state = wa.load_state(state_path)
    if live:
        wa.retry_answer_comments(deps, hist_tasks, res)
        if wa.ingest(cfg, deps, hist_tasks, state, started, run["run_id"], res):
            state["paused_on"] = wa.pause_new_dm(cfg, hist_tasks, active_by_id, started, res, state.get("paused_on", ""))
            res["held"] = wa.hold_stale(cfg, hist_tasks, started)
    wa.select_and_send(cfg, deps, hist_tasks, active_by_id, asked, started, run["run_id"], res, live=live, state=state,
                       eligible=slot_ids)
    res["summary"] = wa.counts_summary(hist_tasks)
    if res["drafts"]:
        _save_draft(paths, run["run_id"], "watch", "\n\n".join(d["text"] for d in res["drafts"]))
    if live:
        state["updated_at"] = started.isoformat(timespec="seconds")
        state["processed"] = dict(list(state["processed"].items())[-500:])
        atomic_write_json(state_path, state)
    _watch_finish(run, res)


def _run_watch_orca_bot(
    run: dict[str, Any], res: dict[str, Any], cfg: dict[str, Any], deps: Any, paths: Paths, hist_tasks: dict[str, Any],
    active_by_id: dict[str, dict], asked: set[str], started: datetime, live: bool, slot_ids: set[str],
) -> None:
    """orca_bot の道: 送るのはラス隊長の Orca 定時（watch_send.py）。ここは答えの取り込みと、送る箱を作るまで。"""
    if live and deps.picks is None:
        live = False
        res["why_off"] = res.get("why_off") or "答えの表（watch_ask_picks）に届かないので新しく聞かない"
    res["mode"] = "live" if live else "preview"
    outbox_path, sent_path = paths.root / wa.OUTBOX_NAME, paths.root / wa.SENT_NAME
    if live:
        try:
            sent = wa.read_json(sent_path, {})
        except Exception as e:  # noqa: BLE001
            sent = None
            res["errors"].append({"where": "watch_sent", "error": f"送った印が読めない（{type(e).__name__}）"})
        if sent is not None:
            wa.reconcile_sent(cfg, hist_tasks, sent, started, res)
        wa.retry_answer_comments(deps, hist_tasks, res)
        if wa.ingest_picks(cfg, deps, hist_tasks, started, run["run_id"], res) and sent is not None:
            wa.ingest_words(cfg, deps, hist_tasks, sent, started, run["run_id"], res)
            before = wa.read_json(outbox_path, {})
            res["sent_skips"] = wa.count_send_skips(before, sent)
            wa.pause_new_dm(cfg, hist_tasks, active_by_id, started, res, before.get("paused_on", ""))
            res["held"] = wa.hold_stale(cfg, hist_tasks, started)
            res["reasked"] = wa.reask_stale_links(cfg, hist_tasks, started)  # 週次へ回した問いは再DMしない
    weekly = cfg.get("cadence") == "weekly"
    if weekly and not wa.digest_day(cfg, started):
        chosen: list[str] = []  # 週1回: まとめの曜日以外は新しく聞かない（答えの取り込み・保留は毎日）
        res["why_off"] = res.get("why_off") or f"週1回のまとめは {cfg['weekly']['weekday']} だけ"
    else:
        ccfg = dict(cfg, per_day=cfg["weekly"]["max_items"]) if weekly else cfg
        chosen = wa.choose(ccfg, deps, hist_tasks, active_by_id, asked, started, res, live=live, eligible=slot_ids)
    try:
        queue = wa.queue_digest if weekly else wa.queue_cards
        items = queue(cfg, deps, hist_tasks, active_by_id, chosen, started, run["run_id"], res, live=live,
                      new_ask_id=deps.new_ask_id or opts_new_ask_id())
    except RuntimeError as e:
        items = []
        res["errors"].append({"where": "watch_card", "error": str(e)})
    if live:
        # 送る箱は毎朝作り直す（前の回の送られなかった物は reconcile で戻した）。送るのはラス隊長の定時
        atomic_write_json(outbox_path, {"v": 1, "run_id": run["run_id"], "generated_at": started.isoformat(timespec="seconds"),
                                        "sender_bot": cfg["sender_bot"], "items": items, "paused_on": res.get("paused_on", "")})
    res["summary"] = wa.counts_summary(hist_tasks)
    if res["drafts"]:
        _save_draft(paths, run["run_id"], "watch", "\n\n".join(d["text"] for d in res["drafts"]))
    _watch_finish(run, res)


def opts_new_ask_id() -> Callable[[], str]:
    try:
        import watch_ask_lib as wal  # noqa: PLC0415

        return wal.new_ask_id
    except Exception:  # noqa: BLE001
        return lambda: "wa-" + secrets.token_hex(8)


def _watch_finish(run: dict[str, Any], res: dict[str, Any]) -> None:
    for k, v in (("watch_sent", res["sent"]), ("watch_answered", res["answered"]), ("watch_held", res["held"]),
                 ("watch_closed", len(res["closed"]))):
        run["counts"][k] = v
    run["writes"]["slack"] += res["writes_slack"]
    run["writes"]["todoist"] += res["writes_todoist"] + 2 * len(res["closed"])
    run["writes"]["supabase"] += res["writes_supabase"]
    run["errors"].extend(res["errors"])
    res["errors"] = len(res["errors"])


def _route_and_notify(
    run: dict[str, Any], paths: Paths, opts: RunOptions, hist_tasks: dict[str, Any],
    active_by_id: dict[str, dict], slot_by_id: dict[str, dict], started: datetime,
) -> None:
    """② → /313/bulk の待ち、③ → 週次の受け渡し、通知・報告の案。外へ出すのはフラグの時だけ。"""
    live = not opts.dry_run
    asked = _asked_by_313(paths, started)
    if asked is None:
        # 313 の質問状況が分からない時は二重質問を避けて ② を載せない
        run["errors"].append({"where": "cleanup_313", "error": "313 片付けの状態が読めないので②を /313/bulk に載せない"})
        cards, gone = [], {"gone": 0, "asked_313": 0}
    else:
        cards, gone = ho.build_bulk_cards(hist_tasks, slot_by_id, asked)
    handoff = ho.build_weekly_handoff(hist_tasks, slot_by_id)
    run["counts"]["queued"] = len(cards)
    run["counts"]["asked_313"] = gone["asked_313"]
    run["counts"]["queued_watch"] = gone.get("watch", 0)
    watch_ids = ho.watch_active_ids(hist_tasks, active_by_id)
    run["counts"]["handoff"] = len(handoff)
    published = False
    if opts.publish and live:
        if opts.sb is None:
            run["errors"].append({"where": "publish", "error": "Supabase の読み口が無いので載せなかった"})
        else:
            try:
                ho.publish(opts.sb, ho.QUEUE_KEY, ho.queue_doc(run["run_id"], started, cards, published=True, watch_ids=watch_ids), started)
                ho.publish(opts.sb, ho.HANDOFF_KEY, ho.handoff_doc(run["run_id"], started, handoff, published=True), started)
                run["writes"]["supabase"] += 2
                published = True
            except Exception as e:  # noqa: BLE001
                run["errors"].append({"where": "publish", "error": type(e).__name__})
    run["published"] = published
    # 手元の写し（題を含むので非公開の置き場だけ）。preview は毎回、本体は sync_meta に載せた回だけ書く
    # → 313 片付けは本体（= 画面に出ている件）だけを外す
    atomic_write_json(paths.root / "bulk_queue.preview.json", ho.queue_doc(run["run_id"], started, cards, published=False, watch_ids=watch_ids))
    atomic_write_json(paths.root / "weekly_handoff.preview.json", ho.handoff_doc(run["run_id"], started, handoff, published=False))
    if published:
        atomic_write_json(paths.bulk_queue, ho.queue_doc(run["run_id"], started, cards, published=True, watch_ids=watch_ids))
        atomic_write_json(paths.weekly_handoff, ho.handoff_doc(run["run_id"], started, handoff, published=True))
    # 通知の案: 新しく待ちに入った件だけ（前に知らせた件は出さない）。313 の質問中は cards に入っていない
    new_cards = [c for c in cards if not (hist_tasks.get(c["id"]) or {}).get("notified_at")]
    url = _bulk_url(started)
    consult = ho.consult_text(new_cards, len(cards), url, pending_cards=cards, today=started.date()) if new_cards else ""
    run["notify"] = {"consult_new": len(new_cards), "consult_sent": False, "hub_sent": False}
    if consult:
        _save_draft(paths, run["run_id"], "consult", consult)
    if opts.send_slack and live:
        poster = opts.poster or _post_default
        if consult and published:  # 画面に載っていないのに「開いて」と送らない
            if poster("consult", consult):
                run["writes"]["slack"] += 1
                run["notify"]["consult_sent"] = True
                for c in new_cards:
                    hist_tasks[c["id"]]["notified_at"] = started.isoformat(timespec="seconds")
            else:
                run["errors"].append({"where": "slack_consult", "error": "送信失敗"})
        elif consult:
            run["notify"]["consult_skip"] = "/313/bulk に載っていないので通知しない（--publish が要る）"


def _run_slot_notice(
    run: dict[str, Any], paths: Paths, opts: RunOptions, active: list[dict], user_id: str,
    slot_cfg: dict[str, Any], started: datetime,
) -> None:
    """枠の外の締切・繰り返しは触らずに知らせるだけ。ここは控えを置くまで（送るのは watch_send.py send）。"""
    live = not opts.dry_run and opts.send_slack and (opts.trigger == "schedule" or opts.watch_ask_send)
    try:
        sent = sl.read_state(paths.root / sl.NOTICE_SENT_NAME)
        rows = sl.notice_rows(active, user_id, started.date(), slot_cfg, sent)
        doc = sl.notice_doc(rows, slot_cfg, started, run["run_id"])
        if doc["text"]:
            _save_draft(paths, run["run_id"], "slot_notice", doc["text"])
        if live:
            sl.write_state(paths.root / sl.NOTICE_NAME, doc)
    except Exception as e:  # noqa: BLE001
        run["errors"].append({"where": "slot_notice", "error": f"枠の外の知らせを用意できない（{type(e).__name__}）"})
        return
    run["slot"]["notice"] = len(rows)


def _bulk_url(now: datetime) -> str:
    try:
        from jarvis_todoist_312_collect import nody_url  # noqa: PLC0415

        return nody_url(ho.BULK_PATH, now)
    except Exception:  # noqa: BLE001
        return "https://jarvis-loopware.vercel.app" + ho.BULK_PATH


def _save_draft(paths: Paths, run_id: str, kind: str, text: str) -> None:
    paths.drafts.mkdir(parents=True, exist_ok=True)
    (paths.drafts / f"{run_id}_{kind}.txt").write_text(text + "\n", encoding="utf-8")


_PACKET_NOTE = (
    "AI分類用。tasks[].task_id ごとに {category: '1'|'2'|'3', reason: '…', snapshot_id: そのまま, large: bool} を"
    " answers.json（{task_id: {...}}）に書き、run --ai-answers で渡す。迷ったら '2'。この材料は非公開の置き場だけに置く"
)


def _packet_row(t: dict, comments: list[dict], snap_id: str, cls: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_id": str(t.get("id")),
        "snapshot_id": snap_id,
        "title": str(t.get("content") or ""),
        "description": str(t.get("description") or "")[:1500],
        "labels": [str(x) for x in (t.get("labels") or [])],
        "due": (t.get("due") or {}).get("date"),
        "deadline": (t.get("deadline") or {}).get("date"),
        "priority": t.get("priority"),
        "recent_comments": [str(c.get("content") or "")[:400] for c in comments[-5:]],
        "rule_result": {k: cls.get(k) for k in ("category", "reason", "rule_ids", "large")},
    }


def _touch_history(
    hist_tasks: dict[str, Any], tid: str, run_id: str, started: datetime, upd: dict[str, Any] | None
) -> None:
    row = hist_tasks.setdefault(tid, {})
    row["last_examined"] = started.date().isoformat()
    row["last_run_id"] = run_id
    if upd:
        row["snapshot"] = upd["snapshot"]
        if "category" in upd:  # 分類した回だけ。変化なしの回は手がかり（コメント数）だけ更新する
            row["last_category"] = upd["category"]
            row["last_evaluated"] = started.isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _paths_from(args: argparse.Namespace) -> Paths:
    return Paths(Path(args.state_dir).expanduser() if args.state_dir else REPO / ".jarvis_state")


def cmd_run(args: argparse.Namespace) -> int:
    paths = _paths_from(args)
    answers = None
    if args.ai_answers:
        try:
            answers = json.loads(Path(args.ai_answers).read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print(f"❌ AI回答ファイルが読めない（{type(e).__name__}）", file=sys.stderr)
            return 2
    work_results = None
    if args.work_results:
        if not args.execute_auto:
            print("❌ --work-results は --execute-auto と一緒に使う", file=sys.stderr)
            return 2
        try:
            wr = json.loads(Path(args.work_results).read_text(encoding="utf-8"))
            work_results = wr.get("results") if isinstance(wr, dict) else wr
            if not isinstance(work_results, list):
                raise ValueError("results が無い")
        except Exception as e:  # noqa: BLE001
            print(f"❌ 作業の結果ファイルが読めない（{type(e).__name__}）", file=sys.stderr)
            return 2
    opts = RunOptions(
        dry_run=args.dry_run,
        max_tasks=max(1, min(args.max_tasks, MAX_TASKS)),
        max_minutes=max(1, min(args.max_minutes, MAX_MINUTES)),
        emit_packet=args.emit_packet,
        ai_answers=answers if isinstance(answers, dict) else None,
        allow_313_window=args.allow_313_window,
        owner_answers=args.owner_answers,
        publish=args.publish,
        send_slack=args.send_slack,
        sb=_default_sb(),
        write_comments=args.write_comments,
        trigger=args.trigger,
        execute_auto=args.execute_auto,
        work_results=work_results,
        detect_done=not args.no_detect_done,
        watch_ask_send=args.watch_ask_send,
    )
    run_id = new_run_id(now_jst())
    print(f"318_run_id={run_id}", flush=True)
    run = execute(paths, Path(args.criteria), dict(os.environ), TodoistReader, opts, run_id=run_id)
    print(run["report_draft"])
    print(f"📎 run_id={run['run_id']} mode={run['mode']} saved={run.get('saved')} log=todoist_318/runs/{run['run_id']}.json")
    return {"success": 0, "stopped": 0, "partial": 1}.get(run["result"], 2)


def _default_sb() -> Callable[..., Any] | None:
    """Supabase の読み書き口（312 の部品を再利用）。鍵が無ければ None（本人回答が要る時は安全停止になる）。"""
    if not (os.environ.get("JARVIS_SUPABASE_URL") and os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")):
        return None
    from jarvis_todoist_312_collect import sb  # noqa: PLC0415

    return sb


def cmd_status(args: argparse.Namespace) -> int:
    paths = _paths_from(args)
    runs = sorted(paths.runs.glob("*.json")) if paths.runs.is_dir() else []
    print(f"lock={'あり' if paths.lock.exists() else 'なし'} stop={'ON' if paths.stop.exists() else 'off'} runs={len(runs)}")
    try:
        owner = ms.get_owner(paths.state_dir)
    except Exception as e:  # noqa: BLE001
        owner = f"読めない（{type(e).__name__}）"
    print(f"朝枠の担当={owner} 朝枠ロック={'あり' if ms.read_lock(paths.state_dir) else 'なし'}")
    if runs:
        last = json.loads(runs[-1].read_text(encoding="utf-8"))
        print(last.get("report_draft", ""))
    return 0


def cmd_unlock(args: argparse.Namespace) -> int:
    paths = _paths_from(args)
    if not args.force:
        print("--force を付けて実行（実行中でないことを確かめてから）", file=sys.stderr)
        return 2
    paths.lock.unlink(missing_ok=True)
    print("ロックを外した")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--state-dir", default=None, help="既定 <repo>/.jarvis_state（worktree から本番 state を読む時に指定）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true", help="履歴を更新しない（内部ログは残す）")
    r.add_argument("--max-tasks", type=int, default=MAX_TASKS)
    r.add_argument("--max-minutes", type=int, default=MAX_MINUTES)
    r.add_argument("--criteria", default=str(REPO / "config" / "todoist_318_criteria.yaml"))
    r.add_argument("--emit-packet", action="store_true", help="AI分類用の材料を packet.json に書く")
    r.add_argument("--ai-answers", default=None, help="Claude Code が書いた分類（answers.json）")
    r.add_argument("--allow-313-window", action="store_true", help="10:15–11:30 でも動かす（313 と重ならないと確かめた時だけ）")
    r.add_argument("--owner-answers", choices=["supabase", "skip"], default="supabase",
                   help="本人回答（owner_decisions）を読む。skip は明示した時だけ（読めない時に黙って skip しない）")
    r.add_argument("--publish", action="store_true", help="②を /313/bulk、③を週次へ載せる（Supabase sync_meta に書く。既定オフ）")
    r.add_argument("--send-slack", action="store_true", help="#consult 通知と #ai-hub 報告を送る（既定オフ。--publish が無いと #consult は送らない）")
    r.add_argument("--write-comments", action="store_true",
                   help="変化があって分類した件に【318】コメントを追記する（既定オフ。内部ログ保存の後・重複確認つき）")
    r.add_argument("--execute-auto", action="store_true",
                   help="①自律実行（既定オフ）: ① の件を実行前確認に通し、作業の材料を work/packet.json に出す。結果は --work-results で取り込む")
    r.add_argument("--work-results", default=None, help="Claude Code が書いた作業の結果（work/results.json）。--execute-auto と一緒に")
    r.add_argument("--no-detect-done", action="store_true",
                   help="済み検出（Gmail・Slack・GitHub に終わった跡があるか探す。読むだけ）を止める。既定はオン")
    r.add_argument("--watch-ask-send", action="store_true",
                   help="手動の回でも答え待ちの DM を送る（--send-slack と一緒に。試し送り用・松野さん宛だけ）。定時の回は --send-slack だけで送る")
    r.add_argument("--trigger", choices=["manual", "schedule"], default="manual",
                   help="schedule は launchd の定時起動用（朝枠の担当が 318 の時だけ動く）")
    r.set_defaults(func=cmd_run)
    s = sub.add_parser("status")
    s.set_defaults(func=cmd_status)
    u = sub.add_parser("unlock")
    u.add_argument("--force", action="store_true")
    u.set_defaults(func=cmd_unlock)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
