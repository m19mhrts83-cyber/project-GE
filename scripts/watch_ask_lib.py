"""判断 DM のボタン（Watch 用の番号の文＋iPhone 用のボタン・2026-12-09）の共通部分。

- ボタンの URL と署名（apps/jarvis-dashboard/lib/watchAskPick.ts と同じ規則）
- 秘密・宛先は ~/git-repos/.env.jarvis_private から読む（値は出さない）
- 押された選択の表 watch_ask_picks（Supabase・service_role）の読み書き
- 送った DM の台帳（Mac の .jarvis_state/watch_ask/sent.jsonl）と「✅ 回答済み」「⏹ 取り下げ」の印（2026-12-10）
  Slack の参照（ref）・問いの文は表に入れない約束なので、ボットが動く Mac の手元に残す。
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Mapping

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_action_keys import sign_link  # noqa: E402

CHANNEL = "wa"
TABLE = "watch_ask_picks"
LINK_TTL_SEC = 7 * 86400
PRIVATE_ENV = Path.home() / "git-repos" / ".env.jarvis_private"
DEFAULT_DASHBOARD = "https://jarvis-dashboard-amber.vercel.app"

CODE_RE = re.compile(r"^[0-9A-Za-z_-]{1,20}$")
ASK_ID_RE = re.compile(r"^wa-[0-9a-f]{16}$")


def load_private_env(path: Path = PRIVATE_ENV, env: dict[str, str] | None = None) -> None:
    """KEY=VALUE の行を、まだ無い名前だけ環境に入れる（値は出さない）。"""
    target = os.environ if env is None else env
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        k, sep, v = line.partition("=")
        k = k.strip()
        if not sep or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", k) or target.get(k):
            continue
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        else:
            v = re.sub(r"\s+#.*$", "", v)
        target[k] = v


def new_ask_id() -> str:
    return "wa-" + secrets.token_hex(8)


def signed_message(ask_id: str, bot: str, item: str, choice: int, label: str) -> str:
    return f"wa:{ask_id}:{bot}:{item}:{choice}:{label}"


def dashboard_base(env: Mapping[str, str] | None = None) -> str:
    e = os.environ if env is None else env
    return (e.get("JARVIS_DASHBOARD_URL") or "").strip().rstrip("/") or DEFAULT_DASHBOARD


def button_url(
    ask_id: str,
    bot: str,
    item: str,
    choice: int,
    label: str,
    *,
    now: float | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """押すと /api/g/wa/{ask_id} で記録されるリンク。鍵が無ければ空文字。"""
    token = sign_link(CHANNEL, signed_message(ask_id, bot, item, choice, label), now, env, ttl_sec=LINK_TTL_SEC)
    if not token:
        return ""
    q = urllib.parse.urlencode({"b": bot, "i": item, "c": str(choice), "l": label, "s": token})
    return f"{dashboard_base(env)}/api/g/wa/{ask_id}?{q}"


# ---------------------------------------------------------------- Supabase（PostgREST）


class Picks:
    """watch_ask_picks を service_role で読む・届けた印を付ける。"""

    def __init__(self, env: Mapping[str, str] | None = None, opener: Any = None) -> None:
        e = os.environ if env is None else env
        self.url = (e.get("JARVIS_SUPABASE_URL") or "").strip().rstrip("/")
        self.key = (e.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if not self.url or not self.key:
            raise RuntimeError("no_supabase_env")
        self.opener = opener or urllib.request.urlopen

    def _req(self, method: str, query: str, body: Any = None) -> Any:
        headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        }
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"{self.url}/rest/v1/{TABLE}?{query}", data=data, headers=headers, method=method)
        with self.opener(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8") or "[]"
        return json.loads(raw)

    def pending(self, bot: str) -> list[dict[str, Any]]:
        if not CODE_RE.match(bot):
            raise ValueError("bad_bot")
        q = urllib.parse.urlencode(
            {
                "select": "ask_id,bot,item,choice,choice_label,picked_at",
                "bot": f"eq.{bot}",
                "delivered_at": "is.null",
                "order": "picked_at.asc",
            }
        )
        return list(self._req("GET", q) or [])

    def mark_delivered(self, ask_id: str, note: str, at_iso: str) -> dict[str, Any] | None:
        """届けた印を付けた行（choice・choice_label 入り）。もう届け済み・無い時は None。"""
        if not ASK_ID_RE.match(ask_id):
            raise ValueError("bad_ask_id")
        q = urllib.parse.urlencode({"ask_id": f"eq.{ask_id}", "delivered_at": "is.null"})
        rows = self._req("PATCH", q, {"delivered_at": at_iso, "delivered_note": note[:200]})
        return rows[0] if rows else None


# ---------------------------------------------------------------- 送った DM の台帳（Mac の手元）

ANSWERED = "✅ 回答済み"
WITHDRAWN = "⏹ 取り下げ"
REACT = {"answered": ":white_check_mark:", "withdrawn": ":black_square_for_stop:"}
VIA = {"button": "ボタン", "reply": "返信"}


def ledger_path(env: Mapping[str, str] | None = None) -> Path:
    e = os.environ if env is None else env
    own = (e.get("WATCH_ASK_LEDGER") or "").strip()
    if own:
        return Path(own).expanduser()
    state = (e.get("JARVIS_STATE_DIR") or "").strip()
    # 別 worktree から打っても同じ台帳になるよう、既定は ~/git-repos の .jarvis_state（ボットはそこで動く）
    base = Path(state).expanduser() if state else Path.home() / "git-repos" / ".jarvis_state"
    return base / "watch_ask" / "sent.jsonl"


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


class Ledger:
    """1 行 1 出来事の JSONL。event=sent（送った）/ answered / withdrawn。後から足すだけ。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or ledger_path()

    def append(self, rec: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def asks(self) -> dict[str, dict[str, Any]]:
        """ask_id ごとに、送った時の中身＋最後の状態（state: open/answered/withdrawn）。"""
        out: dict[str, dict[str, Any]] = {}
        if not self.path.is_file():
            return out
        for raw in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            aid = rec.get("ask_id")
            if not isinstance(aid, str):
                continue
            if rec.get("event") == "sent":
                out[aid] = {**rec, "state": "open"}
            elif aid in out and rec.get("event") in ("answered", "withdrawn"):
                out[aid] = {**out[aid], "state": rec["event"], "last": rec}
        return out

    def find(self, ask_id: str | None = None, bot: str | None = None, item: str | None = None) -> dict[str, Any] | None:
        """ask_id で 1 つ。無ければ ボット＋アイテム の一番新しい問い（まだ開いている物を優先）。"""
        asks = self.asks()
        if ask_id:
            return asks.get(ask_id)
        hits = [a for a in asks.values() if a.get("bot") == bot and a.get("item") == item]
        if not hits:
            return None
        hits.sort(key=lambda a: (a["state"] == "open", a.get("posted_at", "")))
        return hits[-1]


def marked_text(ask: dict[str, Any], state: str, *, choice: int | None = None, label: str = "", via: str = "", reason: str = "") -> str:
    """直した後の DM の文。先頭に印、下に元の題と選択肢（選んだ物に ◀）。ボタンは載せない。"""
    options = list(ask.get("options") or [])
    if state == "answered":
        picked = f"{choice} {label}".strip() if choice else label
        head = f"{ANSWERED}：{picked}" + (f"（{VIA.get(via, via)}）" if via else "")
    else:
        head = f"{WITHDRAWN}" + (f"：{reason}" if reason else "")
    lines = [head, str(ask.get("title") or "")]
    rec = ask.get("recommend")
    for i, o in enumerate(options, 1):
        mark = " ◀" if state == "answered" and choice == i else ""
        lines.append(f"{i} {o}{'⭐' if rec == i else ''}{mark}")
    if state == "withdrawn":
        lines.append("（もう答えなくて大丈夫です）")
    return "\n".join(x for x in lines if x)


Runner = Any  # subprocess.run と同じ形（テストで差し替える）


def _orca(args: list[str], runner: Runner) -> tuple[bool, str]:
    try:
        r = runner(["orca", "slack", *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        return False, type(e).__name__
    msg = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
    return r.returncode == 0, (msg[-1] if msg else f"exit {r.returncode}")


def apply_mark(
    ledger: Ledger,
    ask: dict[str, Any],
    state: str,
    *,
    choice: int | None = None,
    label: str = "",
    via: str = "",
    reason: str = "",
    runner: Runner = None,
    dry_run: bool = False,
) -> tuple[str, str]:
    """元の DM を直して（orca slack edit）リアクションを付け、台帳に残す。

    返り値 (結果, 説明)。結果は marked / already / no_ref / dry_run / edit_failed。
    印が付くのは edit が通った時だけ（リアクションだけ失敗した時は marked で説明に書く）。
    """
    if ask.get("state") != "open":
        last = ask.get("last") or {}
        what = f"{last.get('choice') or ''} {last.get('label') or last.get('reason') or ''}".strip()
        return "already", f"もう印あり（{ask.get('state')}{'：' + what if what else ''}）"
    ref = str(ask.get("ref") or "")
    if not ref.startswith("slack:"):
        return "no_ref", "送った DM の参照が台帳に無い（この仕組みより前の DM か、送信が失敗した）"
    text = marked_text(ask, state, choice=choice, label=label, via=via, reason=reason)
    if dry_run:
        return "dry_run", text
    runner = runner or subprocess.run
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".txt", prefix="watch-ask-mark-", delete=False, encoding="utf-8") as f:
        f.write(text)
        path = f.name
    try:
        ok, msg = _orca(["edit", ref, "--text-file", path], runner)
    finally:
        os.unlink(path)
    if not ok:
        return "edit_failed", f"DM を直せなかった：{msg}"
    rok, rmsg = _orca(["react", ref, REACT[state]], runner)
    rec: dict[str, Any] = {"ask_id": ask["ask_id"], "event": state, "at": now_iso(), "via": via}
    if state == "answered":
        rec.update({"choice": choice, "label": label})
    else:
        rec["reason"] = reason
    if not rok:
        rec["react_error"] = rmsg[:200]
    ledger.append(rec)
    return "marked", "DM を直した" + ("" if rok else f"（リアクションは失敗：{rmsg}）")
