#!/usr/bin/env python3
"""再ログイン「人に頼む口」の依頼（アイテム321 P2・設計案 N10〜N12）。

人が要ると分かったら、手続きは始めずに待つ。依頼の行を作り、Slack に定型の知らせを 1 つ出し、
松野さんが［今やる］を押した時だけ Mac が始める（押した時が在席）。

  - 依頼の行は Supabase の relogin_requests（サイト・種類・状態。パスワードは入れない）
  - 知らせは 7:00〜22:00 だけ。夜に出た依頼は朝 7:00 以降に 1 回。押されなければ朝と夕のまとめに 1 行だけ（連投しない）
  - 知らせのボタンは署名つきリンク（窓口 relogin・短い期限）。GET は確認画面、実行は POST（リンク展開で動かない）
  - 同じサイトの開いている依頼は 1 件だけ（重ねて作らない）
  - 値（画像文字の答え・ログインのコード）は answer 欄に一時だけ。読んだら消し、時間切れでも消す

保存先の差し替え: Store（MemoryStore＝テスト／SupabaseStore＝本番）。
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Protocol
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_relogin_audit as audit  # noqa: E402
from jarvis_action_keys import sign_link  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
TABLE = "relogin_requests"

OPEN_STATES = ("waiting", "start_requested", "running", "awaiting_input", "input_received")
TERMINAL_STATES = ("done", "failed", "later", "manual", "expired", "cancelled")
KINDS = ("captcha", "otp", "app_otp", "missing_info", "locked", "unknown_screen", "password_wrong", "decision")
KIND_LABEL = {
    "captcha": "画像の文字",
    "otp": "ログインのコード",
    "app_otp": "アプリのコード",
    "missing_info": "ログイン情報が無い",
    "locked": "ロックの確認",
    "unknown_screen": "見たことのない画面",
    "password_wrong": "パスワードが違う",
    "decision": "判断",
}
# 松野さんがページで入力できる種類（パスワード・秘密の質問・送金コードの欄は作らない）
INPUT_KINDS = ("captcha", "otp")

NOTICE_START_HOUR = 7
NOTICE_END_HOUR = 22
REQUEST_TTL_HOURS = 24
LINK_TTL_SEC = 12 * 3600  # 知らせのボタンの有効時間（まとめで出し直す）
DIGEST_HOURS = (7, 19)  # 朝と夕のまとめ（その時刻以降の最初の 1 回）


# ---------------------------------------------------------------- 保存先


class Store(Protocol):
    def insert(self, row: dict[str, Any]) -> None: ...
    def get(self, rid: str) -> dict[str, Any] | None: ...
    def update(self, rid: str, fields: dict[str, Any]) -> None: ...
    def list(self, states: tuple[str, ...]) -> list[dict[str, Any]]: ...


class MemoryStore:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    def insert(self, row: dict[str, Any]) -> None:
        self.rows[row["id"]] = dict(row)

    def get(self, rid: str) -> dict[str, Any] | None:
        r = self.rows.get(rid)
        return dict(r) if r else None

    def update(self, rid: str, fields: dict[str, Any]) -> None:
        if rid in self.rows:
            self.rows[rid].update(fields)

    def list(self, states: tuple[str, ...]) -> list[dict[str, Any]]:
        return sorted(
            (dict(r) for r in self.rows.values() if r.get("state") in states),
            key=lambda r: r.get("created_at") or "",
        )


class SupabaseStore:
    """service_role で relogin_requests を読み書きする（Mac 側）。"""

    def __init__(self, client: Any | None = None) -> None:
        if client is None:
            url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
            key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
            if not url or not key:
                raise RuntimeError("no_supabase_env")
            from supabase import create_client

            client = create_client(url, key)
        self.sb = client

    def insert(self, row: dict[str, Any]) -> None:
        self.sb.table(TABLE).insert(row).execute()

    def get(self, rid: str) -> dict[str, Any] | None:
        res = self.sb.table(TABLE).select("*").eq("id", rid).maybe_single().execute()
        data = res.data if hasattr(res, "data") else res
        return dict(data) if data else None

    def update(self, rid: str, fields: dict[str, Any]) -> None:
        self.sb.table(TABLE).update({**fields, "updated_at": iso(now_jst())}).eq("id", rid).execute()

    def list(self, states: tuple[str, ...]) -> list[dict[str, Any]]:
        res = self.sb.table(TABLE).select("*").in_("state", list(states)).order("created_at").execute()
        data = res.data if hasattr(res, "data") else res
        return [dict(r) for r in (data or [])]


# ---------------------------------------------------------------- 依頼


def now_jst() -> datetime:
    return datetime.now(JST)


def iso(dt: datetime) -> str:
    return dt.astimezone(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("+0900", "+09:00").replace("Z", "+00:00"))
    except ValueError:
        return None


def new_request_id() -> str:
    return "rl-" + secrets.token_hex(8)


def in_notice_window(now: datetime) -> bool:
    return NOTICE_START_HOUR <= now.astimezone(JST).hour < NOTICE_END_HOUR


def create_request(
    store: Store,
    *,
    site: str,
    kind: str,
    label: str = "",
    now: datetime | None = None,
    run_id: str = "",
) -> tuple[dict[str, Any], bool]:
    """依頼を作る。同じサイトの開いている依頼があればそれを返す（戻りの bool は新規か）。

    ここでは何も始めない・何も送らない（N10）。知らせは notice_cycle が出す。
    """
    if kind not in KINDS:
        raise ValueError("invalid_kind")
    now = now or now_jst()
    for r in store.list(OPEN_STATES):
        if r.get("site") == site:
            return r, False
    row = {
        "id": new_request_id(),
        "site": site,
        "label": label or site,
        "kind": kind,
        "state": "waiting",
        "created_at": iso(now),
        "expires_at": iso(now + timedelta(hours=REQUEST_TTL_HOURS)),
        "notified_at": None,
        "prompt_image": None,
        "prompt_hint": None,
        "answer": None,
        "answer_at": None,
        "result": None,
    }
    store.insert(row)
    audit.record("request_created", run_id=run_id, site=site, step="N10", actor="program", reason=kind, result="ok")
    return row, True


def expire_stale(store: Store, now: datetime | None = None) -> int:
    """期限切れの依頼を閉じる。入力の一時値（画像・答え）も必ず消す。何も送らない。"""
    now = now or now_jst()
    n = 0
    for r in store.list(OPEN_STATES):
        exp = parse_iso(r.get("expires_at"))
        if exp and exp <= now:
            store.update(r["id"], {"state": "expired", "result": "timeout", "prompt_image": None, "answer": None})
            audit.record("request_expired", site=r.get("site", ""), step="N13", actor="program", result="skipped", reason="timeout")
            n += 1
    return n


# ---------------------------------------------------------------- 知らせ（Slack・タップ形式）


def dashboard_base() -> str:
    return (os.environ.get("JARVIS_DASHBOARD_URL") or "").strip().rstrip("/") or "https://jarvis-dashboard-amber.vercel.app"


def link(rid: str, action: str, now: float | None = None) -> str:
    """署名つきリンク（短い期限）。鍵が無ければ空（ボタンを出さない）。"""
    token = sign_link("relogin", f"rl:{rid}:{action}", now, None, ttl_sec=LINK_TTL_SEC)
    if not token:
        return ""
    return f"{dashboard_base()}/api/g/relogin/{action}/{rid}?s={token}"


def _button(text: str, url: str, style: str | None = None) -> dict[str, Any]:
    b: dict[str, Any] = {"type": "button", "text": {"type": "plain_text", "text": text, "emoji": True}, "url": url}
    if style:
        b["style"] = style
    return b


def build_notice(req: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    """1 件の知らせ。先頭 1 行＝番号＋役割語。1 項目 2 行以内（スマホ）。値・画像は載せない。"""
    rid = req["id"]
    kind = KIND_LABEL.get(req.get("kind", ""), req.get("kind", ""))
    head = "【613 財務ログイン】再ログインに1分ください"
    if req.get("kind") in INPUT_KINDS:
        body = f"{req.get('label') or req.get('site')}\n{kind}を入れるだけです"
    else:
        body = f"{req.get('label') or req.get('site')}\n{kind}（確認だけお願いします）"
    text = f"{head}\n\n{body}\n\n押すまで何も始めません"
    elements = []
    if link(rid, "later", now):
        if req.get("kind") in INPUT_KINDS:
            # 入力が要る依頼だけ［今やる］（押した時に Mac が始める）。分からない画面などは始めるものが無い
            elements.append(_button("今やる", link(rid, "open", now), "primary"))
        elements.append(_button("あとで", link(rid, "later", now)))
        elements.append(_button("このサイトは手動", link(rid, "manual", now), "danger"))
    blocks: list[dict[str, Any]] = [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]
    if elements:
        blocks.append({"type": "actions", "elements": elements})
    else:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": "（署名の鍵が未設定のためボタンを出せません）"}]})
    return {"text": head, "blocks": blocks, "username": "613 財務ログイン"}


def build_digest(open_waiting: list[dict[str, Any]], *, now: float | None = None) -> dict[str, Any]:
    """朝・夕のまとめ。1 行＋最大 3 件。連投しない。"""
    names = "、".join((r.get("label") or r.get("site", "")) for r in open_waiting[:3])
    more = f"（ほか{len(open_waiting) - 3}件）" if len(open_waiting) > 3 else ""
    head = f"【613 財務ログイン】再ログイン待ち {len(open_waiting)}件"
    text = f"{head}\n\n{names}{more}\n\n押すまで何も始めません"
    elements = []
    first = open_waiting[0]
    url = link(first["id"], "open", now)
    if url:
        elements.append(_button("今やる", url, "primary"))
    blocks: list[dict[str, Any]] = [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]
    if elements:
        blocks.append({"type": "actions", "elements": elements})
    return {"text": head, "blocks": blocks, "username": "613 財務ログイン"}


Poster = Callable[[dict[str, Any]], bool]


def _hub_webhook() -> str:
    url = (os.environ.get("SLACK_WEBHOOK_AI_TEAM_HUB") or os.environ.get("SLACK_WEBHOOK_AI_TEAM_REPORT") or "").strip()
    if url:
        return url
    env_file = Path.home() / "git-repos" / ".env.jarvis_private"
    if env_file.is_file():
        script = 'set -a; source "$1"; set +a; printf "%s" "${SLACK_WEBHOOK_AI_TEAM_HUB:-$SLACK_WEBHOOK_AI_TEAM_REPORT}"'
        try:
            return subprocess.run(["/bin/zsh", "-c", script, "zsh", str(env_file)], capture_output=True, text=True, timeout=20).stdout.strip()
        except Exception:
            return ""
    return ""


def slack_poster(payload: dict[str, Any]) -> bool:
    """#ai-hub へ Webhook で出す。届いたと確かめられた時だけ True（結果不明・失敗・未設定は False）。"""
    url = _hub_webhook()
    if not url:
        return False
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, OSError):
        return False


def _state_path() -> Path:
    return audit.state_dir() / "relogin_notice_state.json"


def _load_state() -> dict[str, Any]:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(st: dict[str, Any]) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def notice_cycle(store: Store, *, now: datetime | None = None, poster: Poster | None = None, link_now: float | None = None) -> dict[str, int]:
    """知らせを出す 1 周。夜は出さない（朝 7 時以降の次の周で出る）。出せなかった知らせは次の周でやり直す。

    1. まだ知らせていない waiting を 1 件ずつ（窓の中だけ）
    2. 朝(7時)・夕(19時)のまとめ：知らせ済みで押されていない waiting が残っていれば 1 回だけ 1 行
    """
    now = now or now_jst()
    post = poster or slack_poster
    sent = digest = 0
    if not in_notice_window(now):
        return {"sent": 0, "digest": 0, "deferred": len([r for r in store.list(("waiting",)) if not r.get("notified_at")])}
    waiting = store.list(("waiting",))
    for r in waiting:
        if r.get("notified_at"):
            continue
        if post(build_notice(r, now=link_now)):
            store.update(r["id"], {"notified_at": iso(now)})
            audit.record("request_notice", site=r.get("site", ""), step="N11", actor="program", result="ok", reason=r.get("kind", ""))
            sent += 1
        else:
            audit.record("request_notice", site=r.get("site", ""), step="N11", actor="program", result="failed", reason="slack_not_confirmed")
    # まとめ
    pending = [r for r in store.list(("waiting",)) if r.get("notified_at") and (parse_iso(r["notified_at"]) or now) < now - timedelta(minutes=30)]
    if pending:
        st = _load_state()
        due = [h for h in DIGEST_HOURS if now.hour >= h]
        if due:
            key = f"{now.strftime('%Y-%m-%d')}@{max(due)}"  # 直近の枠（朝 or 夕）を 1 日 1 回ずつ
            if key not in (st.get("digests") or []) and post(build_digest(pending, now=link_now)):
                st["digests"] = (st.get("digests") or [])[-6:] + [key]
                _save_state(st)
                digest += 1
    return {"sent": sent, "digest": digest, "deferred": 0}
