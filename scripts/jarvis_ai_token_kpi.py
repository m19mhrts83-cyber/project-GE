#!/usr/bin/env python3
"""アイテム649 AI のトークン消費の KPI（第1段）: この Mac の記録から、成果物1件ごと・日ごとに数を集めて Supabase へ入れる。

ルールのみ・LLM なし。本文・プロンプトの中身は読まない／書かない（数とメタ情報だけ）。
  - 読む物: Claude Code の ~/.claude/projects/**/*.jsonl のうち、応答の usage・モデル・作業場所（cwd）・
    セッションの題名（custom-title。定時なら「<定時の名前> run N」）。
    Codex の ~/.codex/sessions/**/*.jsonl のうち、token_count・turn_context のモデル・cwd、
    ~/.codex/session_index.jsonl の題名（thread_name）。
  - 結びつけ（成果物1件＝Orca のアイテム番号・定時の名前・ボット）:
      工兵の作業場所（~/orca/workspaces/…）→ Orca の orchestration.db（読み取り専用）の振った仕事 → 仕事の題名・指示の「アイテムNNN」
      ボットのホーム（~/.orca/bots/<dir>）→ 題名が「… run N」なら定時（名前で束ねる）、ほかはそのボットのふだんの会話
      どれにも当たらない物は「その他」に場所の種類で入れる（0 で埋めず、数えた上で「結びつけ先なし」と出す）
  - 1つの応答が複数の行・複数のファイル（再開・分岐）に出るので、Claude は message.id、Codex は（時刻・直近の使用量）で重複を除く。

トークンは 新規入力・キャッシュ書き込み・キャッシュ読み・出力 を分けて持つ（合計だけで比べない）。
  Claude: input_tokens＝新規入力、cache_creation_input_tokens、cache_read_input_tokens、output_tokens（思考を含む）。
  Codex: input_tokens は キャッシュ読み（cached_input_tokens）と書き込み（cache_write_input_tokens）を含むので、
         新規入力＝input − cached − cache_write。output_tokens は推論（reasoning_output_tokens）を含む。

  python3 scripts/jarvis_ai_token_kpi.py                       # 直近8日を集めて表示だけ
  python3 scripts/jarvis_ai_token_kpi.py --since 2026-12-13    # 過去分（記録が残っている範囲）
  python3 scripts/jarvis_ai_token_kpi.py --since 2026-12-13 --push   # Supabase の ai_token_usage_daily へ入れる
  python3 scripts/jarvis_ai_token_kpi.py --json                # 機械向け

定時: launchd の dashboard_push_runner.sh（毎日）に相乗りする（--push・直近8日を入れ直す）。専用のスケジューラは作らない。
表と入れ方: apps/jarvis-dashboard/supabase/migrations/20261226_ai_token_usage.sql（入れ直しは関数1本で日の範囲ごと置き換え）。
説明の正本: docs/AIエージェントチーム/79_KPIボード_20261223.md の「9枚目 トークン」。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
HOME = Path.home()
CLAUDE_DIR = HOME / ".claude" / "projects"
CODEX_DIRS = [HOME / ".codex" / "sessions", HOME / ".codex" / "archived_sessions"]
CODEX_INDEX = HOME / ".codex" / "session_index.jsonl"
ORCA_DIR = HOME / "Library" / "Application Support" / "orca"
ORCA_DB = ORCA_DIR / "orchestration.db"
BOTS_DIR = HOME / ".orca" / "bots"
WORKSPACES = HOME / "orca" / "workspaces"
STATE_DIR = HOME / ".local" / "state" / "ai-token-kpi"
LINKS_PATH = STATE_DIR / "links.json"  # 定時の回→セッション・ボットの対応を貯める（Orca の履歴は古い回から消えるため）
SYNC_KEY = "ai_token_kpi"
# launchd では PATH に Orca が無いことがあるので、アプリの中の CLI を先に探す
ORCA_BIN = next((str(p) for p in [Path("/Applications/Orca.app/Contents/Resources/bin/orca")] if p.exists()), "orca")
DEFAULT_DAYS = 8

ITEM_RE = re.compile(r"アイテム\s*(\d{2,4})")
ITEM_ONLY_RE = re.compile(r"^(日本語で|アイテム\s*\d+\s*$)")
RUN_RE = re.compile(r"^(.*\S)\s+run\s+\d+$")
BOT_CODE_RE = re.compile(r"^[★☆]?(\d{3})")

# 契約（枠）ごとに分ける。効率の比較は同じ契約・同じ測った範囲どうしだけ
CONTRACT_CLAUDE = "claude_max"
CONTRACT_CODEX_DEFAULT = "chatgpt"

# 第1段で表に載せる「測れない／枠%だけ」の相手（決まった案 2）。値を 0 で埋めない
COVERAGE: list[dict[str, str]] = [
    {"agent": "Claude Code（ボット・工兵・定時）", "contract": "claude_max", "measure": "measured",
     "link": "作業場所→Orca の振った仕事→アイテム番号／題名「… run N」→定時", "note": "この Mac の記録だけ。claude.ai のチャット・クラウド実行は含まない"},
    {"agent": "Codex（アルテイシア・工兵・定時）", "contract": "chatgpt", "measure": "measured",
     "link": "作業場所→Orca の振った仕事／題名（session_index）→定時", "note": "この Mac の Codex だけ。ChatGPT のチャットは含まない"},
    {"agent": "Cursor（ジャービス）", "contract": "cursor", "measure": "pct_only",
     "link": "結びつけ不可（月枠の%だけ）", "note": "ai_usage_now の月枠%。トークンの記録はこの Mac に無い"},
    {"agent": "Antigravity（アングラ）", "contract": "antigravity", "measure": "pct_only",
     "link": "結びつけ不可（枠の%だけ）", "note": "ai_usage_now の枠%"},
    {"agent": "ホーク（Grok Bot）", "contract": "grok", "measure": "pct_only",
     "link": "定時ごとの割合は本人が週1で出す（第2段で受け口を作る）", "note": "週枠%は metrics ai_usage_now_pct（grok_bot）"},
    {"agent": "番頭さん（Muse）", "contract": "muse", "measure": "unavailable",
     "link": "取れない（ふだんのチャット）", "note": "渡し方は第2段の案"},
    {"agent": "ジュゲム（寿限無）", "contract": "jugemu", "measure": "unavailable",
     "link": "取れない（ふだんのチャット）", "note": "Codex で動いた分だけは上の Codex に入る（作業場所で分けられれば）"},
    {"agent": "GenCode（フライデー）", "contract": "gencode", "measure": "unavailable",
     "link": "取れない（手で橋渡し）", "note": "クレジットは本人申告"},
]


# ------------------------------------------------------------------ 共通
def _parse_ts(s: Any) -> datetime | None:
    if not s or not isinstance(s, str):
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _int(v: Any) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def _jsonl_files(dirs: Iterable[Path], since: datetime) -> Iterator[Path]:
    floor = since.timestamp()
    for d in dirs:
        if not d.is_dir():
            continue
        for f in d.rglob("*.jsonl"):
            try:
                if f.stat().st_mtime >= floor:
                    yield f
            except OSError:
                continue


def _lines(path: Path) -> Iterator[str]:
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            yield from fh
    except OSError:
        return


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def item_of(*texts: str | None) -> str | None:
    for t in texts:
        m = ITEM_RE.search(t or "")
        if m:
            return m.group(1)
    return None


# ------------------------------------------------------------------ 結びつけの材料（Orca）
@dataclass
class Dispatch:
    created: float  # epoch 秒
    task_id: str
    title: str
    item: str | None


@dataclass
class Links:
    """作業場所・セッション → 成果物1件 を決める材料。"""
    dispatches: dict[str, list[Dispatch]] = field(default_factory=dict)  # 作業場所のパス → 振った仕事（古い順）
    worktree_names: dict[str, str] = field(default_factory=dict)  # パス → Orca の表示名
    worktree_bot: dict[str, str] = field(default_factory=dict)  # パス → 持ち主のボット番号
    run_sessions: dict[str, str] = field(default_factory=dict)  # 定時の回のセッション ID → 定時の名前
    bot_home_code: dict[str, str] = field(default_factory=dict)  # ~/.orca/bots/<dir> → ボット番号
    bot_names: dict[str, str] = field(default_factory=dict)  # ボット番号 → 呼び名
    codex_titles: dict[str, str] = field(default_factory=dict)  # Codex のスレッド ID → 題名
    notes: list[str] = field(default_factory=list)  # 読めなかった材料（黙って捨てない）


def _orca_json(args: list[str]) -> Any:
    try:
        p = subprocess.run([ORCA_BIN, *args, "--json"], capture_output=True, text=True, timeout=120)
        d = json.loads(p.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None
    return d.get("result") if isinstance(d, dict) and d.get("ok") else None


def bot_code(name: str) -> str | None:
    m = BOT_CODE_RE.match(name or "")
    return m.group(1) if m else None


def bot_nick(name: str) -> str:
    return (name or "").split("_")[-1] or name


BOILER_RE = re.compile(r"^(日本語で|#+\s*(目的|背景|対象|やること|注意)\s*$)")


def task_title_of(title: str | None, spec: str | None) -> str:
    """仕事の呼び名。題名が決まり文句（「日本語で作業・報告…」）なら、指示の大見出し → 決まり文句でない最初の行 の順で探す。"""
    t = (title or "").strip()
    if t and not BOILER_RE.match(t):
        return t
    lines = [ln.strip() for ln in (spec or "").splitlines() if ln.strip()]
    h1 = next((ln for ln in lines if re.match(r"^#\s", ln)), None)
    if h1:
        return h1.lstrip("# ").strip()
    return next((ln.lstrip("# ").strip() for ln in lines if not BOILER_RE.match(ln) and not ln.startswith("#")), t)


def load_dispatches(db: Path = ORCA_DB) -> dict[str, list[Dispatch]]:
    out: dict[str, list[Dispatch]] = defaultdict(list)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        rows = con.execute(
            """select coalesce(w.worktree_id, json_extract(w.start_options,'$.resolvedWorktreeId')) wt,
                      w.created_at, t.id, coalesce(t.task_title, t.display_name, ''), substr(t.spec, 1, 600)
                 from worker_dispatches w
                 join dispatch_contexts d on d.id = w.dispatch_id
                 join tasks t on t.id = d.task_id"""
        ).fetchall()
    finally:
        con.close()
    for wt, created, tid, title, spec in rows:
        if not wt:
            continue
        path = str(wt).split("::", 1)[-1]
        try:
            ts = datetime.fromisoformat(str(created)).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            ts = 0.0
        out_title = task_title_of(title, spec)
        out[path].append(Dispatch(ts, tid, out_title[:120], item_of(title, spec)))
    for v in out.values():
        v.sort(key=lambda d: d.created)
    return dict(out)


def load_links(state_path: Path = LINKS_PATH) -> Links:
    lk = Links()
    saved = _load_json(state_path) or {}
    lk.run_sessions.update(saved.get("run_sessions") or {})
    lk.worktree_names.update(saved.get("worktree_names") or {})
    lk.worktree_bot.update(saved.get("worktree_bot") or {})

    try:
        lk.dispatches = load_dispatches()
    except sqlite3.Error as e:
        lk.notes.append(f"Orca の振った仕事を読めない（{type(e).__name__}）。工兵はアイテムに結びつかない")

    bots = _orca_json(["bot", "list"])
    bot_by_id: dict[str, str] = {}
    if isinstance(bots, dict):
        for b in bots.get("bots") or []:
            c = bot_code(b.get("name", ""))
            if c:
                bot_by_id[b.get("id")] = c
                lk.bot_names[c] = bot_nick(b.get("name", ""))
    else:
        lk.notes.append("orca bot list を読めない")
    for d in BOTS_DIR.iterdir() if BOTS_DIR.is_dir() else []:
        # SOUL.md の見出し1行だけ（本文は読まない）
        try:
            with (d / "SOUL.md").open(encoding="utf-8") as fh:
                head = next((ln for ln in fh if ln.startswith("#")), "")
        except OSError:
            continue
        c = bot_code(head.lstrip("# ").strip())
        if c:
            lk.bot_home_code[d.name] = c
            lk.bot_names.setdefault(c, bot_nick(head.lstrip("# ").strip()))

    wts = _orca_json(["worktree", "list", "--limit", "5000"])
    if isinstance(wts, dict):
        for w in wts.get("worktrees") or []:
            p = w.get("path")
            if not p:
                continue
            if w.get("displayName"):
                lk.worktree_names[p] = str(w["displayName"])[:120]
            owner = (w.get("botOwner") or {}).get("botId")
            if owner in bot_by_id:
                lk.worktree_bot[p] = bot_by_id[owner]
    else:
        lk.notes.append("orca worktree list を読めない（作業場所の表示名は前回までの写し）")

    runs = _orca_json(["automations", "runs"])
    autos = _orca_json(["automations", "list"])
    names = {a.get("id"): a.get("name") for a in ((autos or {}).get("automations") or [])} if isinstance(autos, dict) else {}
    if isinstance(runs, dict):
        for r in runs.get("runs") or []:
            sid = (r.get("usage") or {}).get("providerSessionId")
            if sid:
                nm = names.get(r.get("automationId")) or RUN_RE.sub(r"\1", r.get("title") or "")
                if nm:
                    lk.run_sessions[sid] = nm
    else:
        lk.notes.append("orca automations runs を読めない（定時はセッションの題名で見分ける）")

    for ln in _lines(CODEX_INDEX):
        try:
            d = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if d.get("id") and d.get("thread_name"):
            lk.codex_titles[d["id"]] = str(d["thread_name"])[:160]
    return lk


def save_links(lk: Links, state_path: Path = LINKS_PATH) -> None:
    _save_json(state_path, {"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            "run_sessions": lk.run_sessions, "worktree_names": lk.worktree_names,
                            "worktree_bot": lk.worktree_bot})


# ------------------------------------------------------------------ 成果物1件を決める
@dataclass
class Unit:
    lane: str  # worker（工兵）／automation（定時）／bot_chat（ボットのふだんの会話）／other
    kind: str  # item／task／workspace／automation／bot／other
    id: str
    label: str
    bot: str | None = None


def _other(cwd: str) -> Unit:
    c = cwd or ""
    if c == str(HOME / "git-repos"):
        return Unit("other", "other", "git-repos", "git-repos 本体（手動・launchd の claude -p など）")
    if c.startswith(("/private/tmp", "/tmp", "/private/var/folders")):
        # 一時フォルダは最初の段の名前（末尾の数字を除く）で束ねる。何の仕事かは名前からの推測しかできない
        head = re.sub(r"\d+$", "", (c.split("/tmp/", 1)[1] if "/tmp/" in c else "").split("/", 1)[0]) or "tmp"
        hint = "（YouTube の要約とみられる・推測）" if head.startswith("yt") else ""
        return Unit("other", "other", f"tmp:{head}", f"一時フォルダ {head}…{hint}")
    if "/Library/Application Support/Claude" in c:
        return Unit("other", "other", "claude_desktop", "Claude デスクトップの作業")
    if "/.claude/worktrees/" in c or "/git-repos/.claude/" in c:
        return Unit("other", "other", "claude_worktrees", "Claude Code の古い作業場所（Orca 以前）")
    if c in (str(HOME), ""):
        return Unit("other", "other", "home", "ホーム（Miss Lemon の会話など）")
    return Unit("other", "other", "elsewhere", "その他の場所")


def resolve(cwd: str, title: str | None, session_id: str, first_ts: float, lk: Links) -> Unit:
    cwd = cwd or ""
    # 定時の回（Orca の履歴、またはセッションの題名「… run N」）
    auto = lk.run_sessions.get(session_id)
    if not auto and title:
        m = RUN_RE.match(title.strip())
        auto = m.group(1) if m else None
    bots_prefix = str(BOTS_DIR) + "/"
    if cwd.startswith(bots_prefix):
        home = cwd[len(bots_prefix):].split("/", 1)[0]
        code = lk.bot_home_code.get(home) or home
        if auto:
            return Unit("automation", "automation", auto, auto, code)
        return Unit("bot_chat", "bot", code, f"{code} {lk.bot_names.get(code, '')}（ふだんの会話・タスク未特定）".strip(), code)
    ws_prefix = str(WORKSPACES) + "/"
    if cwd.startswith(ws_prefix):
        parts = cwd[len(ws_prefix):].split("/")
        root = ws_prefix + "/".join(parts[:2]) if len(parts) >= 2 else cwd
        cands = lk.dispatches.get(root) or []
        # その作業場所で、このセッションより前に振られた一番新しい仕事（同じ名前の作業場所の使い回しに備える）
        before = [d for d in cands if d.created <= first_ts + 300]
        d = (before or cands)[-1] if cands else None
        bot = lk.worktree_bot.get(root)
        name = lk.worktree_names.get(root) or parts[1] if len(parts) >= 2 else cwd
        if auto:
            return Unit("automation", "automation", auto, auto, bot)
        it = (d.item if d else None) or item_of(lk.worktree_names.get(root))
        if it:
            # 呼び名はそのアイテムで最初に振った仕事の題名（同じアイテムの工兵・やり直し・点検は1件に束ねる）
            same = sorted((x for ds in lk.dispatches.values() for x in ds if x.item == it), key=lambda x: x.created)
            first = next((x for x in same if not ITEM_ONLY_RE.match(x.title)), same[0] if same else d)
            title = re.sub(r"^#?\s*アイテム\s*\d+\s*", "", first.title if first else "").strip()
            return Unit("worker", "item", it, f"アイテム{it}" + (f" {title}" if title else ""), bot)
        if d:
            return Unit("worker", "task", d.task_id, d.title or name, bot)
        return Unit("worker", "workspace", parts[1] if len(parts) >= 2 else cwd, name, bot)
    if auto:
        return Unit("automation", "automation", auto, auto, None)
    return _other(cwd)


# ------------------------------------------------------------------ 数える
TOK = ("input_new", "cache_write", "cache_read", "output", "reasoning")


@dataclass
class Bucket:
    requests: int = 0
    sessions: set[str] = field(default_factory=set)
    tok: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TOK, 0))
    sub_requests: int = 0  # サブエージェント（工兵の下の点検など）の応答の数


def _day(ts: datetime) -> str:
    return ts.astimezone(JST).date().isoformat()


@dataclass
class Collected:
    buckets: dict[tuple, Bucket] = field(default_factory=lambda: defaultdict(Bucket))
    labels: dict[tuple, str] = field(default_factory=dict)  # (kind, id) → 呼び名
    files: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    dup: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def add(self, day: str, provider: str, contract: str, model: str, unit: Unit, sid: str, tok: dict[str, int], sidechain: bool = False) -> None:
        k = (day, provider, contract, model, unit.lane, unit.kind, unit.id, unit.bot or "")
        b = self.buckets[k]
        b.requests += 1
        b.sessions.add(sid)
        if sidechain:
            b.sub_requests += 1
        for t in TOK:
            b.tok[t] += tok.get(t, 0)
        self.labels[(unit.kind, unit.id)] = unit.label


def collect_claude(since: datetime, until: datetime, lk: Links, out: Collected, root: Path = CLAUDE_DIR) -> None:
    seen: set[str] = set()
    # セッションごとの材料（最初の作業場所・題名・最初の時刻）と応答
    meta: dict[str, dict[str, Any]] = defaultdict(dict)
    recs: list[tuple] = []
    # 古いファイルから読む（分岐・再開で写った同じ応答は、元のセッションの方に数える）
    files = sorted(_jsonl_files([root], since), key=lambda f: (f.stat().st_mtime_ns, str(f)))
    for f in files:
        out.files["claude"] += 1
        for ln in _lines(f):
            if '"custom-title"' in ln and '"customTitle"' in ln:
                try:
                    d = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                if d.get("sessionId") and d.get("customTitle"):
                    meta[d["sessionId"]]["title"] = str(d["customTitle"])
                continue
            if '"usage"' not in ln or '"assistant"' not in ln:
                continue
            try:
                d = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if d.get("type") != "assistant":
                continue
            msg = d.get("message") if isinstance(d.get("message"), dict) else {}
            u = msg.get("usage")
            model = msg.get("model")
            if not isinstance(u, dict) or model in (None, "<synthetic>"):
                continue
            ts = _parse_ts(d.get("timestamp"))
            sid = d.get("sessionId") or f.stem
            m = meta[sid]
            if d.get("cwd") and not d.get("isSidechain") and "cwd" not in m:
                m["cwd"] = d["cwd"]
            m.setdefault("cwd_any", d.get("cwd") or "")
            if ts and (m.get("first") is None or ts.timestamp() < m["first"]):
                m["first"] = ts.timestamp()
            if not ts or ts < since or ts >= until:
                continue
            mid = msg.get("id") or d.get("requestId") or d.get("uuid")
            if mid in seen:
                out.dup["claude"] += 1
                continue
            seen.add(mid)
            det = u.get("output_tokens_details") if isinstance(u.get("output_tokens_details"), dict) else {}
            recs.append((sid, ts, str(model), bool(d.get("isSidechain")), {
                "input_new": _int(u.get("input_tokens")),
                "cache_write": _int(u.get("cache_creation_input_tokens")),
                "cache_read": _int(u.get("cache_read_input_tokens")),
                "output": _int(u.get("output_tokens")),
                "reasoning": _int(det.get("thinking_tokens")),
            }))
    units: dict[str, Unit] = {}
    for sid, ts, model, side, tok in recs:
        if sid not in units:
            m = meta.get(sid, {})
            units[sid] = resolve(m.get("cwd") or m.get("cwd_any", ""), m.get("title"), sid, m.get("first") or ts.timestamp(), lk)
        out.add(_day(ts), "claude_code", CONTRACT_CLAUDE, model, units[sid], sid, tok, side)


def collect_codex(since: datetime, until: datetime, lk: Links, out: Collected, dirs: list[Path] | None = None) -> None:
    seen: set[tuple] = set()
    for f in _jsonl_files(dirs or CODEX_DIRS, since):
        out.files["codex"] += 1
        sid = f.stem
        cwd = ""
        model = "unknown"
        plan = None
        first: float | None = None
        prev_total: int | None = None
        pending: list[tuple] = []
        for ln in _lines(f):
            if '"session_meta"' not in ln and '"turn_context"' not in ln and '"token_count"' not in ln:
                continue
            try:
                d = json.loads(ln)
            except json.JSONDecodeError:
                continue
            p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
            ts = _parse_ts(d.get("timestamp"))
            if d.get("type") == "session_meta":
                sid = p.get("id") or sid
                cwd = cwd or p.get("cwd") or ""
                if ts:
                    first = ts.timestamp() if first is None else min(first, ts.timestamp())
                continue
            if d.get("type") == "turn_context":
                model = p.get("model") or model
                cwd = cwd or p.get("cwd") or ""
                continue
            if p.get("type") != "token_count" or not ts:
                continue
            rl = p.get("rate_limits")
            if isinstance(rl, dict) and rl.get("plan_type"):
                plan = rl["plan_type"]
            info = p.get("info")
            if not isinstance(info, dict):
                continue
            last = info.get("last_token_usage") or {}
            total = _int((info.get("total_token_usage") or {}).get("total_tokens"))
            # 同じ累計の繰り返し（同じ回の知らせが2回）は数えない
            if prev_total is not None and total == prev_total:
                continue
            prev_total = total
            key = (d.get("timestamp"), json.dumps(last, sort_keys=True))
            if key in seen:
                out.dup["codex"] += 1
                continue
            seen.add(key)
            if ts < since or ts >= until:
                continue
            inp = _int(last.get("input_tokens"))
            cached = _int(last.get("cached_input_tokens"))
            cw = _int(last.get("cache_write_input_tokens"))
            tok = {"input_new": max(0, inp - cached - cw), "cache_write": cw, "cache_read": cached,
                   "output": _int(last.get("output_tokens")), "reasoning": _int(last.get("reasoning_output_tokens"))}
            if sum(tok.values()) == 0:
                continue
            pending.append((ts, model, tok))
        if not pending:
            continue
        unit = resolve(cwd, lk.codex_titles.get(sid), sid, first or pending[0][0].timestamp(), lk)
        contract = f"chatgpt_{plan}" if plan else CONTRACT_CODEX_DEFAULT
        for ts, mdl, tok in pending:
            out.add(_day(ts), "codex", contract, mdl, unit, sid, tok)


# ------------------------------------------------------------------ 行にする
def rows_of(out: Collected) -> list[dict[str, Any]]:
    rows = []
    for (day, provider, contract, model, lane, kind, uid, bot), b in sorted(out.buckets.items()):
        rows.append({
            "day": day, "provider": provider, "contract": contract, "model": model, "lane": lane,
            "unit_kind": kind, "unit_id": uid, "unit_label": out.labels.get((kind, uid), uid)[:160], "bot": bot,
            "measure": "measured", "requests": b.requests, "sessions": len(b.sessions), "sub_requests": b.sub_requests,
            **b.tok,
        })
    return rows


def summary(rows: list[dict[str, Any]], out: Collected, lk: Links, since: datetime, until: datetime) -> dict[str, Any]:
    by_lane: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(TOK, 0))
    for r in rows:
        for t in TOK:
            by_lane[f"{r['provider']}:{r['lane']}"][t] += r[t]
    return {
        "generated_at": datetime.now(JST).isoformat(timespec="seconds"),
        "since": since.astimezone(JST).date().isoformat(),
        "until": (until.astimezone(JST) - timedelta(seconds=1)).date().isoformat(),
        "rows": len(rows),
        "files": dict(out.files),
        "duplicates_skipped": dict(out.dup),
        "by_lane": {k: dict(v) for k, v in sorted(by_lane.items())},
        "coverage": COVERAGE,
        "notes": lk.notes,
        "source": "scripts/jarvis_ai_token_kpi.py（この Mac の Claude Code・Codex の記録。本文は読まない）",
    }


# ------------------------------------------------------------------ Supabase
def push(rows: list[dict[str, Any]], meta: dict[str, Any], since_day: str, until_day: str, client: Any = None) -> bool:
    """日ごとに ai_token_replace_day（1日分をまるごと置き換え）。最後に sync_meta の ai_token_kpi へ説明を写す。
    どこかで失敗したら、そこで止めて False（入った日・入らなかった日を出す。黙って成功にしない）。"""
    if client is None:
        url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
        key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if not url or not key:
            print("# supabase skip: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
            return False
        from supabase import create_client  # noqa: PLC0415

        client = create_client(url, key)
    cur = date.fromisoformat(since_day)
    last = date.fromisoformat(until_day)
    done: list[str] = []
    try:
        while cur <= last:
            day_rows = [r for r in rows if r["day"] == cur.isoformat()]
            client.rpc("ai_token_replace_day", {"p_day": cur.isoformat(), "p_rows": day_rows}).execute()
            done.append(cur.isoformat())
            cur += timedelta(days=1)
        client.table("sync_meta").upsert({"key": SYNC_KEY, "value": json.dumps(meta, ensure_ascii=False),
                                          "updated_at": datetime.now(timezone.utc).isoformat()}, on_conflict="key").execute()
    except Exception as e:  # 鍵や URL は出さない（型と短い文だけ）
        print(f"# supabase 失敗（入った日 {done[0] if done else '—'}〜{done[-1] if done else '—'}・{cur.isoformat()} で止まった）: "
              f"{type(e).__name__}: {str(e)[:160]}", file=sys.stderr)
        return False
    print(f"# pushed {len(rows)} rows ({since_day}..{until_day})", file=sys.stderr)
    return True


# ------------------------------------------------------------------ 表示
def weight(r: dict[str, Any]) -> float:
    """並べる目安（入力換算）。料金の比率で重み付けした推測で、枠の減り方そのものではない。"""
    if r["provider"] == "codex":
        return r["input_new"] + r["cache_write"] + 0.1 * r["cache_read"] + 8 * r["output"]
    return r["input_new"] + 1.25 * r["cache_write"] + 0.1 * r["cache_read"] + 5 * r["output"]


def render(rows: list[dict[str, Any]], meta: dict[str, Any], top: int = 10) -> str:
    agg: dict[tuple, dict[str, Any]] = {}
    for r in rows:
        k = (r["contract"], r["unit_kind"], r["unit_id"])
        a = agg.setdefault(k, {"label": r["unit_label"], "w": 0.0, "models": defaultdict(float), **dict.fromkeys(TOK, 0), "requests": 0})
        a["w"] += weight(r)
        a["models"][r["model"]] += weight(r)
        a["requests"] += r["requests"]
        for t in TOK:
            a[t] += r[t]
    lines = [f"# AI トークン消費 {meta['since']}〜{meta['until']}（行 {meta['rows']}・記録 {meta['files']}・重複除外 {meta['duplicates_skipped']}）"]
    for n in meta["notes"]:
        lines.append(f"# 注意: {n}")
    for contract in sorted({k[0] for k in agg}):
        lines.append(f"\n## {contract} 上位{top}（並び＝入力換算の目安）")
        items = sorted(((k, v) for k, v in agg.items() if k[0] == contract), key=lambda kv: -kv[1]["w"])[:top]
        for (c, kind, uid), v in items:
            mdl = max(v["models"].items(), key=lambda x: x[1])[0]
            lines.append(f"- {v['label']}［{kind}］ 目安{v['w'] / 1e6:.1f}M｜新規{v['input_new'] / 1e3:.0f}k 書込{v['cache_write'] / 1e6:.2f}M 読{v['cache_read'] / 1e6:.1f}M 出{v['output'] / 1e3:.0f}k｜応答{v['requests']}｜主なモデル {mdl}")
    return "\n".join(lines)


# ------------------------------------------------------------------ 確認用の写し（表側のビューと同じ束ね方）
def _week(day: str) -> str:
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def view_weekly(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """ai_token_weekly と同じ（週×provider×契約×モデル×持ち場）。"""
    agg: dict[tuple, dict[str, Any]] = {}
    days: dict[tuple, set[str]] = defaultdict(set)
    for r in rows:
        k = (_week(r["day"]), r["provider"], r["contract"], r["model"], r["lane"])
        a = agg.setdefault(k, {"week_start": k[0], "provider": k[1], "contract": k[2], "model": k[3], "lane": k[4],
                               "requests": 0, "sub_requests": 0, **dict.fromkeys(TOK, 0), "weight": 0.0})
        days[k].add(r["day"])
        for t in ("requests", "sub_requests", *TOK):
            a[t] += r[t]
        a["weight"] += weight(r)
    out = []
    for k, a in sorted(agg.items()):
        out.append({**a, "days": len(days[k]), "weight": round(a["weight"])})
    return out


def view_units(rows: list[dict[str, Any]], week: str | None = None) -> list[dict[str, Any]]:
    """ai_token_unit_total（week を渡すと ai_token_unit_weekly のその週）と同じ。"""
    by: dict[tuple, dict[str, Any]] = {}
    for r in rows:
        if week and _week(r["day"]) != week:
            continue
        k = (r["contract"], r["unit_kind"], r["unit_id"])
        a = by.setdefault(k, {"contract": k[0], "unit_kind": k[1], "unit_id": k[2], "unit_label": r["unit_label"], "bot": r["bot"],
                              "lane": r["lane"], "provider": r["provider"], "models_w": defaultdict(float),
                              "requests": 0, "sub_requests": 0, "input_new": 0, "cache_write": 0, "cache_read": 0, "output": 0, "weight": 0.0})
        a["unit_label"] = max(a["unit_label"], r["unit_label"])
        a["bot"] = max(a["bot"], r["bot"])
        for t in ("requests", "sub_requests", "input_new", "cache_write", "cache_read", "output"):
            a[t] += r[t]
        w = weight(r)
        a["weight"] += w
        a["models_w"][r["model"]] += w
    out = []
    for a in by.values():
        mw = a.pop("models_w")
        out.append({**a, "top_model": max(mw.items(), key=lambda x: x[1])[0], "models": len(mw), "weight": round(a["weight"])})
    return sorted(out, key=lambda x: -x["weight"])


def pct_text_local() -> dict[str, str]:
    """確認用: この Mac の ai-usage と、ホークの週枠の読み。読めない契約は入れない（0% と書かない）。"""
    out: dict[str, str] = {}
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import jarvis_ai_usage_snapshot as snap  # noqa: PLC0415

        now = datetime.now(timezone.utc).timestamp()
        for r in snap.normalize(snap.collect(now), now):
            c = {"claude": "claude_max", "codex": "chatgpt", "cursor": "cursor", "antigravity": "antigravity"}.get(r.get("agent"))
            if c and r.get("used_percent") is not None:
                t = f"{r['label']} {round(r['used_percent'])}%"
                out[c] = f"{out[c]}・{t}" if c in out else t
        g = snap.read_grok_usage(now)
        if g:
            out["grok"] = f"週枠 {round(g['used_percent'])}%"
    except Exception as e:  # 読めなくても写しは作る
        print(f"# 枠%を読めない: {type(e).__name__}", file=sys.stderr)
    return out


def fixture(rows: list[dict[str, Any]], meta: dict[str, Any], top: int = 10) -> dict[str, Any]:
    wk = view_weekly(rows)
    last = wk[-1]["week_start"] if wk else None
    units = view_units(rows)
    week_units = view_units(rows, last) if last else []
    pick = lambda us, p: [u for u in us if u["provider"] == p][:top]  # noqa: E731
    return {"weekly": wk, "top": {p: pick(units, p) for p in ("claude_code", "codex")},
            "topWeek": {p: pick(week_units, p) for p in ("claude_code", "codex")}, "meta": meta, "pct": pct_text_local()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--since", help="この日（JST）から。既定は直近8日")
    ap.add_argument("--until", help="この日（JST）まで（含む）。既定は今日")
    ap.add_argument("--push", action="store_true", help="Supabase の ai_token_usage_daily へ入れる")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--fixture", help="画面の写し用に、表側のビューと同じ形の JSON をここへ書く（本番では使わない）")
    a = ap.parse_args(argv)
    today = datetime.now(JST).date()
    d0 = date.fromisoformat(a.since) if a.since else today - timedelta(days=DEFAULT_DAYS - 1)
    d1 = date.fromisoformat(a.until) if a.until else today
    since = datetime.combine(d0, datetime.min.time(), JST)
    until = datetime.combine(d1 + timedelta(days=1), datetime.min.time(), JST)

    lk = load_links()
    out = Collected()
    collect_claude(since, until, lk, out)
    collect_codex(since, until, lk, out)
    save_links(lk)
    rows = rows_of(out)
    meta = summary(rows, out, lk, since, until)
    if a.json:
        print(json.dumps({"meta": meta, "rows": rows}, ensure_ascii=False))
    else:
        print(render(rows, meta, a.top))
    if a.fixture:
        _save_json(Path(a.fixture), fixture(rows, meta, a.top))
        print(f"# fixture: {a.fixture}", file=sys.stderr)
    if a.push:
        return 0 if push(rows, meta, d0.isoformat(), d1.isoformat()) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
