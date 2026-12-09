"""判断 DM のボタン（Watch 用の番号の文＋iPhone 用のボタン・2026-12-09）の共通部分。

- ボタンの URL と署名（apps/jarvis-dashboard/lib/watchAskPick.ts と同じ規則）
- 秘密・宛先は ~/git-repos/.env.jarvis_private から読む（値は出さない）
- 押された選択の表 watch_ask_picks（Supabase・service_role）の読み書き
"""

from __future__ import annotations

import json
import os
import re
import secrets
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

    def mark_delivered(self, ask_id: str, note: str, at_iso: str) -> bool:
        if not ASK_ID_RE.match(ask_id):
            raise ValueError("bad_ask_id")
        q = urllib.parse.urlencode({"ask_id": f"eq.{ask_id}", "delivered_at": "is.null"})
        rows = self._req("PATCH", q, {"delivered_at": at_iso, "delivered_note": note[:200]})
        return bool(rows)
