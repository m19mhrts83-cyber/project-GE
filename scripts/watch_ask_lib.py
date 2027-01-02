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
from datetime import datetime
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

    def insert(self, ask_id: str, bot: str, item: str, choice: int, label: str) -> bool:
        """答えを表へ入れる（ボタンの POST と同じ行）。もう入っている（主キー重複）時は False。"""
        if not ASK_ID_RE.match(ask_id) or not CODE_RE.match(bot) or not CODE_RE.match(item):
            raise ValueError("bad_ask")
        try:
            self._req("POST", "", {"ask_id": ask_id, "bot": bot, "item": item, "choice": choice, "choice_label": label[:80]})
        except urllib.error.HTTPError as e:
            if e.code == 409:
                return False
            raise
        return True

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
VIA = {"button": "ボタン", "reply": "返信", "item": "アイテムで回答"}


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
            elif aid in out and rec.get("event") == "digested":
                # まとめ DM に載せた（2026-12-19）。ref は まとめ DM のもの
                out[aid] = {**out[aid], "queued": False, "digest_id": rec.get("digest_id"), "letter": rec.get("letter"), "ref": rec.get("ref") or "", "digested_at": rec.get("at")}
            elif aid in out and rec.get("event") in ("answered", "withdrawn"):
                out[aid] = {**out[aid], "state": rec["event"], "last": rec}
            elif aid in out and rec.get("event") == "item_choice":
                # アイテムでの答えが Slack の選択肢の何番に当たるか（比べるためだけ・アイテム567）
                out[aid] = {**out[aid], "item_choice": rec.get("choice")}
            elif aid in out and rec.get("event") == "noted":
                # 両側の答えの突き合わせ（2026-12-20・アイテム567）。印の下に 1 行足す
                out[aid] = {**out[aid], "last": {**(out[aid].get("last") or {}), "note": rec.get("note") or ""}, "noted": rec.get("kind") or "note"}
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


# ---------------------------------------------------------------- まとめ通知（2026-12-19・アイテム554）
# 判断 DM は既定で待ち行列（queue.jsonl）に積み、30分ごとに scripts/watch_ask_digest.py が 1 通にまとめて送る。

DIGEST_MAX = 5
DIGEST_QUIET_FROM = 23  # 23:00〜7:00 は送らない
DIGEST_QUIET_UNTIL = 7
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

# 同じ案件の質問は朝と夜にまとめる（2027-01-02・アイテム889・松野さん「判断・答え・対応だけ通知」）。
# 「同じ案件」＝同じボット・同じアイテム（collect／supersede と同じ物差し）。その日まだ何も出していなければ
# 今までどおり30分の回で出す。その日にもう1回出した案件の2回目以降だけ、朝・夜の回まで待ち行列に置く。
# すぐ出す例外: ①期限のある物・急ぎ＝--now（待ち行列を通らない）②やり取りの最中＝前の問いに答えてから
# CONVERSATION_SEC 以内の続き ③松野さんへの答え＝そもそも問い（この道）ではない。
DIGEST_SLOT_HOURS = (7, 21)  # 朝・夜の回（時）。この時間帯は待たせた問いも出す。時刻を変える時はここだけ
CONVERSATION_SEC = 2 * 3600


class Queue:
    """まとめ待ちの索引。1 行 1 出来事の JSONL（queue＝積む／dequeue＝外す）。問いの中身は台帳 sent.jsonl にある。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or ledger_path().parent / "queue.jsonl"

    def _append(self, rec: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def enqueue(self, ask_id: str, bot: str, item: str) -> None:
        self._append({"event": "queue", "ask_id": ask_id, "bot": bot, "item": item, "at": now_iso()})

    def dequeue(self, ask_id: str, reason: str) -> None:
        self._append({"event": "dequeue", "ask_id": ask_id, "reason": reason, "at": now_iso()})

    def pending(self) -> list[dict[str, Any]]:
        """まだ外れていない物を、積んだ順（古い順）で。"""
        order: dict[str, dict[str, Any]] = {}
        if not self.path.is_file():
            return []
        for raw in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            aid = rec.get("ask_id")
            if not isinstance(aid, str):
                continue
            if rec.get("event") == "queue":
                order.pop(aid, None)
                order[aid] = rec
            elif rec.get("event") == "dequeue":
                order.pop(aid, None)
        return list(order.values())


def supersede(ledger: Ledger, queue: Queue, bot: str, item: str, keep: str | None = None) -> list[str]:
    """同じボット・アイテムの、まだ送っていない古い問いを外す（新しい方だけ残す）。外した ask_id を返す。"""
    asks = ledger.asks()
    out = []
    if item == "test":  # 試し（--item test）は別々の問いなので置き換えない
        return out
    for q in queue.pending():
        aid = q["ask_id"]
        if aid == keep or q.get("bot") != bot or q.get("item") != item:
            continue
        if asks.get(aid, {}).get("state") == "open":
            ledger.append({"ask_id": aid, "event": "withdrawn", "at": now_iso(), "via": "digest", "reason": "同じアイテムの新しい問いに置き換え"})
        queue.dequeue(aid, "superseded")
        out.append(aid)
    return out


def ask_tag(ask: dict[str, Any]) -> str:
    """行の頭の名前（どのボットのどのアイテムか）。例 大佐337／大佐試し。"""
    item = str(ask.get("item") or "")
    return f"{ask.get('bot_name') or ask.get('bot')}{'試し' if item == 'test' else item}"


def ask_question(ask: dict[str, Any]) -> str:
    q = ask.get("question")
    if q:
        return str(q)
    return re.sub(r"^【[^】]*】", "", str(ask.get("title") or "")).strip()


def _option_line(ask: dict[str, Any]) -> str:
    rec = ask.get("recommend")
    return " ".join(f"{i}{o}{'⭐' if rec == i else ''}" for i, o in enumerate(ask.get("options") or [], 1))


def render_digest(entries: list[dict[str, Any]]) -> str:
    """まとめ DM の文。entries は letter 付きの ask（state・last も見る）。答え済みの行は ✅、取り下げは ⏹。"""
    entries = sorted(entries, key=lambda a: str(a.get("letter") or ""))
    all_test = all(str(a.get("item")) == "test" for a in entries)
    lines = [f"【判断まとめ {len(entries)}件{'・試し' if all_test else ''}】"]
    open_letters = []
    for a in entries:
        head = f"{a.get('letter')} {ask_tag(a)} {ask_question(a)}"
        st = a.get("state", "open")
        if st == "answered":
            last = a.get("last") or {}
            ch = last.get("choice")
            opts = a.get("options") or []
            pick = f"{ch}{opts[ch - 1]}" if isinstance(ch, int) and 1 <= ch <= len(opts) else str(last.get("label") or "")
            if last.get("via") == "item":
                pick = f"✅アイテムで回答済み{'：' + pick if pick else ''}"
            note = str(last.get("note") or "")
            lines += [f"{'⚠' if note.startswith('⚠') else '✅'} {head}", f"  → {pick}"] + ([f"  {note.lstrip('⚠ ')}"] if note else [])
        elif st == "withdrawn":
            reason = (a.get("last") or {}).get("reason") or ""
            lines += [f"⏹ {head}", f"  取り下げ{'：' + reason if reason else ''}"]
        else:
            lines += [head, f"  {_option_line(a)}"]
            open_letters.append(str(a.get("letter")))
    if open_letters:
        ex = " ".join(f"{l}{i}" for i, l in enumerate(open_letters[:2], 1))
        lines.append(f"→ 「{ex}」で返信（音声OK・一部だけでも可）")
    return "\n".join(lines)


def digest_entries(ledger: Ledger, digest_id: str) -> list[dict[str, Any]]:
    return [a for a in ledger.asks().values() if a.get("digest_id") == digest_id]


def render_digest_for(ledger: Ledger, ask: dict[str, Any], state: str, *, choice: int | None = None, label: str = "", reason: str = "", via: str = "", note: str = "") -> str:
    """この問いを state にした後の、まとめ DM 全体の文。"""
    entries = []
    for a in digest_entries(ledger, str(ask.get("digest_id"))):
        if a["ask_id"] == ask["ask_id"]:
            last = {"choice": choice, "label": label, "via": via, "note": note} if state == "answered" else {"reason": reason}
            a = {**a, "state": state, "last": last}
        entries.append(a)
    return render_digest(entries)


def in_quiet_hours(now: float | None = None) -> bool:
    h = time.localtime(time.time() if now is None else now).tm_hour
    return h >= DIGEST_QUIET_FROM or h < DIGEST_QUIET_UNTIL


def _epoch(iso: Any) -> float | None:
    """台帳の時刻（%Y-%m-%dT%H:%M:%S%z）→ 秒。読めなければ None。"""
    try:
        return datetime.strptime(str(iso), "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except ValueError:
        return None


def _shown_at(ask: dict[str, Any]) -> float | None:
    """松野さんに出た時刻。まとめに載せた時刻、または --now などで直接送った時刻。待ち行列の中は None。"""
    if ask.get("digest_id"):
        return _epoch(ask.get("digested_at"))
    if ask.get("queued"):
        return None
    return _epoch(ask.get("posted_at"))


def in_slot_hour(now: float | None = None) -> bool:
    return time.localtime(time.time() if now is None else now).tm_hour in DIGEST_SLOT_HOURS


def is_held(ask: dict[str, Any], asks: dict[str, dict[str, Any]], now: float | None = None) -> bool:
    """この待ち行列の問いを、次の朝・夜の回まで置くか。

    置く＝同じボット・アイテムの前の問いが今日（現地の日付）すでに松野さんへ出ていて、朝・夜の回でなく、
    しかも前の問いに答えて CONVERSATION_SEC 以内の続き（やり取りの最中）でもない時。
    置かない（すぐ出す）＝その日の最初の問い／朝・夜の回／やり取りの最中／試し（test）。
    """
    if str(ask.get("item")) == "test":
        return False
    t = time.time() if now is None else now
    if in_slot_hour(t):
        return False
    today = time.strftime("%Y-%m-%d", time.localtime(t))
    prior_today = False
    for a in asks.values():
        if a.get("ask_id") == ask.get("ask_id") or a.get("bot") != ask.get("bot") or a.get("item") != ask.get("item"):
            continue
        shown = _shown_at(a)
        if shown is None or time.strftime("%Y-%m-%d", time.localtime(shown)) != today:
            continue
        prior_today = True
        answered = _epoch((a.get("last") or {}).get("at")) if a.get("state") == "answered" else None
        if answered is not None and 0 <= t - answered <= CONVERSATION_SEC:
            return False  # やり取りの最中: 答えた直後の続きはすぐ出す
    return prior_today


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
    if ask.get("queued") and not ref:
        # まとめ DM に載せる前（待ち行列の中）。送らずに外すだけ
        rec_q: dict[str, Any] = {"ask_id": ask["ask_id"], "event": state, "at": now_iso(), "via": via}
        rec_q.update({"choice": choice, "label": label} if state == "answered" else {"reason": reason})
        if dry_run:
            return "dry_run", "まとめにまだ載せていない問い。待ち行列から外す"
        ledger.append(rec_q)
        Queue(ledger.path.parent / "queue.jsonl").dequeue(ask["ask_id"], state)
        return "marked", "まとめに載せる前だったので、待ち行列から外した"
    if not ref.startswith("slack:"):
        return "no_ref", "送った DM の参照が台帳に無い（この仕組みより前の DM か、送信が失敗した）"
    if ask.get("digest_id"):
        text = render_digest_for(ledger, ask, state, choice=choice, label=label, reason=reason, via=via)
    else:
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


def annotate(ledger: Ledger, ask: dict[str, Any], note: str, kind: str, *, runner: Runner = None, dry_run: bool = False) -> tuple[str, str]:
    """答え済みの問いの印の下に 1 行（note）を足す（DM の編集。新しい投稿はしない）。台帳に noted を残す。

    返り値 (結果, 説明)。結果は noted / already / no_ref / dry_run / edit_failed。
    """
    if ask.get("noted"):
        return "already", "もう書き足し済み"
    ref = str(ask.get("ref") or "")
    rec = {"ask_id": ask["ask_id"], "event": "noted", "kind": kind, "note": note, "at": now_iso()}
    if not ref.startswith("slack:"):
        if not dry_run:
            ledger.append(rec)
        return "no_ref", "DM に載せていない問い（台帳にだけ残す）"
    last = ask.get("last") or {}
    if ask.get("digest_id"):
        text = render_digest_for(ledger, ask, "answered", choice=last.get("choice"), label=str(last.get("label") or ""), via=str(last.get("via") or ""), note=note)
    else:
        text = marked_text(ask, "answered", choice=last.get("choice"), label=str(last.get("label") or ""), via=str(last.get("via") or "")) + f"\n{note}"
    if dry_run:
        return "dry_run", text
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".txt", prefix="watch-ask-note-", delete=False, encoding="utf-8") as f:
        f.write(text)
        path = f.name
    try:
        ok, msg = _orca(["edit", ref, "--text-file", path], runner or subprocess.run)
    finally:
        os.unlink(path)
    if not ok:
        rec["edit_error"] = msg[:200]
    ledger.append(rec)  # 失敗しても二度は試さない（台帳に残す）
    return ("noted", "DM に 1 行足した") if ok else ("edit_failed", f"DM を直せなかった：{msg}")
