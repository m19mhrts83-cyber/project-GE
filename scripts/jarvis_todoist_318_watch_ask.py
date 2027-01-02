#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""318 Todoist消化係 — 答え待ち（②）を1日 per_day 件ずつ（12/23〜1件）、Apple Watch で答えられる番号選択 DM で聞く.

2026-12-09 依頼（アイテム380）。形は大佐の watch-ask（~/.orca/bots/001/skills/watch-ask/SKILL.md）に合わせる。
設定（宛先・件数など・差し替えの印つき）は config/todoist_318_watch_ask.yaml の1か所だけ。

毎朝の 318（jarvis_todoist_318_triage.py の execute）から呼ぶ:
  0. 読み戻しの直し（sweep_answers）: 待ち（pending）の件のうち、もう Todoist に無い物は「消えた」、
     最後に分類した後に /313/bulk 等で答えがある物は「回答取込」にする。
     ← 期限の無い件は毎日の確認に入らず、答えても 318 が読み戻さないまま待ちが増えて見えていた（12/9 の実測で 70 件中 48 件が回答済み・24 件が消えていた）
  1. 返事の取り込み（ingest）: 前に出した DM のスレッド返信・直下の返信を読み、番号・言葉を選択肢に当てる。
     owner_decisions（surface=todoist_313）に残す → 済み・やめるは既存の GHA cleanup reflect が完了にする（削除しない）。
     Todoist に【318】コメントで答えを残し、DM に「受けました」を1行返す
  2. 72時間答えが無い物は週次へ回す。聞き直さず、遅れた返信は取り込む
  3. 選ぶ: 待ちの古い順。前に DM で出した物・313 が聞いている物・繰り返しタスクは出さない
  4. DM の前に済みの照合: 313 週の整理の A（貼られた PR・Issue がすべて済み等・config/todoist_313_weekly.yaml）に当たる物は
     313 の決まりどおり先に閉じて（7日戻せる）、報告で知らせる側へ回す。「済んだか照らし合わせて」とは聞かない
  5. 1件1通で DM（【318 Todoist消化係：A】答え待ち｜アイテム380｜番号で返信 …）

送る・閉じる・書くのは live の時だけ（本実行・--send-slack・定時の回。手で試すのは --watch-ask-send を付けた時だけ）。
それ以外は「出す予定」を下書きに残すだけ。返事が読めない（トークンに im:history が無い等）時は送らない。
"""
from __future__ import annotations

import json
import re
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import jarvis_todoist_318_ask_once as ao
import jarvis_todoist_318_slot as sl

REPO = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO / "config" / "todoist_318_watch_ask.yaml"
STATE_NAME = "watch_ask.json"  # .jarvis_state/todoist_318/ の下（DM の場所と処理済みの返事。題は書かない）
LABELS = "ABCDEFGH"
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")  # datetime.weekday() の順
ACTIVE_STATES = ("queued", "asked", "hold", "weekly")  # weekly は週次へ渡す。再DM・通常bulkには出さない
NEED_SCOPES = {"chat:write", "im:history"}
ANSWER_SURFACE = "todoist_313"
ORIGIN = "318_watch"
HOLD_AFTER_DEFER_DAYS = 14

SENSITIVE_RE = re.compile(r"(パスワード|暗証|PIN|ＰＩＮ|口座|ログインID|password|passwd|pw[:：])", re.I)
URL_RE = re.compile(r"https?://\S+")
MAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
DIGITS_RE = re.compile(r"\d[\d\- ]{5,}\d")


class ConfigError(ValueError):
    pass


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    try:
        import yaml  # type: ignore  # noqa: PLC0415
    except ImportError as e:
        raise ConfigError("PyYAML が無い") from e
    try:
        d = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise ConfigError(f"{path.name} が無い") from e
    except Exception as e:  # noqa: BLE001
        raise ConfigError(f"{path.name} が壊れている（{type(e).__name__}）") from e
    if not isinstance(d, dict):
        raise ConfigError("形が想定外")
    try:
        opts = [{"no": int(o["num"]), "label": str(o["label"]), "action": str(o["action"])} for o in d.get("options") or []]
        cfg = {
            "enabled": bool(d.get("enabled", False)),
            "dm_user": str(d.get("dm_user") or "").strip(),
            "token_env": str(d.get("token_env") or "SLACK_BOT_TOKEN"),
            "per_day": int(d.get("per_day", 3)),
            "hold_after_days": int(d["hold_after_days"]),
            "max_pending": int(d["max_pending"]),
            "item_no": str(d.get("item_no") or "-"),
            "agent_label": str(d.get("agent_label") or "318 Todoist消化係"),
            "options": opts,
            "precheck_max": int(d.get("precheck_max", 10)),
            "transport": str(d.get("transport") or "orca_bot"),
            "bot_code": str(d.get("bot_code") or "318"),
            "sender_bot": str(d.get("sender_bot") or ""),
            "send_within_hours": int(d.get("send_within_hours", 20)),
            "reply_check_min_hours": int(d.get("reply_check_min_hours", 12)),
            "links_valid_from": str(d.get("links_valid_from") or "").strip(),
            "cadence": str(d.get("cadence") or "daily"),
            "weekly": {"weekday": str((d.get("weekly") or {}).get("weekday") or "mon").strip().lower(),
                       "max_items": int((d.get("weekly") or {}).get("max_items", 8)),
                       "to": str((d.get("weekly") or {}).get("to") or "").strip()},
        }
    except (TypeError, ValueError, KeyError) as e:
        raise ConfigError(f"値の形が想定外（{e}）") from e
    if not re.fullmatch(r"[UW][A-Z0-9]{6,}", cfg["dm_user"]):
        raise ConfigError("dm_user は Slack のユーザー ID（U…）")
    if not 1 <= cfg["per_day"] <= len(LABELS) or cfg["hold_after_days"] < 1:
        raise ConfigError(f"per_day は 1〜{len(LABELS)}・hold_after_days は1以上")
    if cfg["max_pending"] < 0:
        raise ConfigError("max_pending は0以上")
    if not 2 <= len(opts) <= 4 or {o["action"] for o in opts} - {"close", "defer", "drop"}:
        raise ConfigError("options は2〜4個・action は close／defer／drop")
    if cfg["transport"] not in ("orca_bot", "slack_api"):
        raise ConfigError("transport は orca_bot か slack_api")
    if not re.fullmatch(r"[0-9A-Za-z_-]{1,20}", cfg["bot_code"]):
        raise ConfigError("bot_code は英数字・-・_ の20字まで")
    if sorted(o["no"] for o in opts) != list(range(1, len(opts) + 1)):
        raise ConfigError("options の num は 1 から順に")
    if cfg["cadence"] not in ("daily", "weekly"):
        raise ConfigError("cadence は daily か weekly")
    if cfg["cadence"] == "weekly":
        w = cfg["weekly"]
        if w["weekday"] not in WEEKDAYS:
            raise ConfigError("weekly.weekday は mon〜sun")
        if not 1 <= w["max_items"] <= 20:
            raise ConfigError("weekly.max_items は 1〜20")
        if not w["to"]:
            raise ConfigError("weekly.to（送り先）が空")
    if cfg["links_valid_from"]:
        at = _dt(cfg["links_valid_from"])
        if not at or not at.tzinfo:
            raise ConfigError("links_valid_from は時差つきの日時（例 2026-12-13T10:10:00+09:00）")
    return cfg


# ---------------------------------------------------------------------------
# Slack の口（chat.postMessage と DM の読み取りだけ）
# ---------------------------------------------------------------------------


class SlackDM:
    def __init__(self, token: str, user: str, timeout: int = 20):
        self._token = token
        self.user = user
        self._timeout = timeout

    def _call(self, method: str, params: dict[str, Any] | None = None, *, post: bool = False) -> tuple[dict[str, Any], Any]:
        h = {"Authorization": f"Bearer {self._token}"}
        if post:
            req = urllib.request.Request(f"https://slack.com/api/{method}", data=json.dumps(params or {}).encode("utf-8"),
                                         headers={**h, "Content-Type": "application/json; charset=utf-8"}, method="POST")
        else:
            q = ("?" + urllib.parse.urlencode(params)) if params else ""
            req = urllib.request.Request(f"https://slack.com/api/{method}{q}", headers=h)
        with urllib.request.urlopen(req, timeout=self._timeout) as r:
            return json.loads(r.read().decode("utf-8")), r.headers

    def scopes(self) -> set[str]:
        d, headers = self._call("auth.test")
        if not d.get("ok"):
            raise RuntimeError(f"auth.test: {d.get('error')}")
        return {s.strip() for s in str(headers.get("x-oauth-scopes") or "").split(",") if s.strip()}

    def post(self, text: str, *, channel: str = "", thread_ts: str = "") -> tuple[str, str]:
        body: dict[str, Any] = {"channel": channel or self.user, "text": text, "unfurl_links": False}
        if thread_ts:
            body["thread_ts"] = thread_ts
        d, _ = self._call("chat.postMessage", body, post=True)
        if not d.get("ok"):
            raise RuntimeError(f"chat.postMessage: {d.get('error')}")
        return str(d.get("channel") or ""), str(d.get("ts") or "")

    def history(self, channel: str, oldest: str) -> list[dict[str, Any]]:
        d, _ = self._call("conversations.history", {"channel": channel, "oldest": oldest, "limit": 200})
        if not d.get("ok"):
            raise RuntimeError(f"conversations.history: {d.get('error')}")
        return list(d.get("messages") or [])

    def replies(self, channel: str, ts: str) -> list[dict[str, Any]]:
        d, _ = self._call("conversations.replies", {"channel": channel, "ts": ts, "limit": 200})
        if not d.get("ok"):
            raise RuntimeError(f"conversations.replies: {d.get('error')}")
        return [m for m in (d.get("messages") or []) if str(m.get("ts")) != ts]


# ---------------------------------------------------------------------------
# 純粋な部品（テスト対象）
# ---------------------------------------------------------------------------


def redact(text: str, limit: int) -> str:
    """DM に出す前の伏せ字: URL・メール・長い数字（口座・電話）を消し、秘密の語がある時は全体を伏せる。"""
    s = " ".join(str(text or "").split())
    if SENSITIVE_RE.search(s):
        return "（秘密の語を含むので伏せ字。Todoist で見てください）"
    s = URL_RE.sub("", s)
    s = MAIL_RE.sub("●", s)
    s = DIGITS_RE.sub("●●", s)
    s = s.strip()
    return s[:limit] + ("…" if len(s) > limit else "")


def _dt(s: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def sweep_answers(
    hist_tasks: dict[str, Any], active_by_id: dict[str, dict], owner_answers: dict[str, dict[str, str]], today: date,
) -> dict[str, int]:
    """待ち（② pending）の読み戻し漏れを直す。消えた → gone、最後の分類より後の本人回答 → answered。"""
    n = {"gone": 0, "answered": 0}
    for tid, row in hist_tasks.items():
        if row.get("last_category") != "2" or row.get("queue_state") != "pending":
            continue
        if tid not in active_by_id:
            row["queue_state"] = "gone"
            n["gone"] += 1
            continue
        ans = owner_answers.get(tid) or {}
        at, ev = _dt(ans.get("decided_at")), _dt(row.get("last_evaluated"))
        if not ans.get("action") or not at or (ev and at.tzinfo and ev.tzinfo and at <= ev):
            continue
        rc = ""
        if ans["action"] in ("defer", "keep"):
            rc = (at.date() + timedelta(days=HOLD_AFTER_DEFER_DAYS)).isoformat()
        elif ans["action"] == "reschedule":
            du = ((active_by_id[tid].get("due") or {}).get("date") or "")[:10]
            rc = du or (today + timedelta(days=HOLD_AFTER_DEFER_DAYS)).isoformat()
        row.update(queue_state="answered", owner_answer=ans, recheck_on=rc)
        n["answered"] += 1
    return n


def pending_since(row: dict[str, Any]) -> str:
    return str(row.get("pending_since") or row.get("last_evaluated") or "")


def pick_candidates(
    hist_tasks: dict[str, Any], active_by_id: dict[str, dict], asked_313: set[str],
) -> list[str]:
    """DM に出してよい待ちを古い順に。前に DM で出した物（答え・保留も）・313 が聞いている物・繰り返しは出さない。"""
    out = []
    for tid, row in hist_tasks.items():
        if row.get("last_category") != "2" or row.get("queue_state") != "pending":
            continue
        t = active_by_id.get(tid)
        if not t or tid in asked_313 or row.get("watch_ask"):
            continue
        if (t.get("due") or {}).get("is_recurring"):
            continue
        out.append(tid)
    return sorted(out, key=lambda x: (pending_since(hist_tasks[x]), x))


def context_line(t: dict, projects: dict[str, str], active_by_id: dict[str, dict],
                 hide: set[str] | frozenset[str] = frozenset()) -> str:
    parts = []
    pj = projects.get(str(t.get("project_id") or ""))
    if pj:
        parts.append(redact(pj, 16))
    parent = active_by_id.get(str(t.get("parent_id") or ""))
    if parent:
        parts.append(redact(parent.get("content") or "", 20))
    labels = [str(x) for x in (t.get("labels") or []) if str(x) not in hide][:2]
    if labels:
        parts.append("・".join(redact(x, 10) for x in labels))
    return "＞".join(parts) or "（プロジェクト不明）"


_REASON_PLAIN = (  # 318 の内部の言い方 → 松野さん向けの一言（先頭一致）
    ("範囲外の操作を申告", "AIが調べた先で、本人が決める所が残った"),
    ("迷ったら②", "AIだけで進めてよい決め手が無い"),
    ("松野さんの判断が要る", "お金・対外・削除など本人が決める印がある"),
    ("①の実行前確認: 承認が要る操作の語", "送る・払うなど承認の要る操作が入る"),
)
_TAG_ONLY_RE = re.compile(r"^(?:\s*[【\[][^】\]]{0,20}[】\]]\s*)+$")


def reason_text(reason: str) -> str:
    r = str(reason or "").removeprefix("318: ").strip()
    for head, plain in _REASON_PLAIN:
        if r.startswith(head):
            return plain
    return redact(r.split("（")[0] or "本人の判断が要る", 30)


def first_memo(desc: str) -> str:
    """説明の最初の意味のある行（【Jarvis】だけ・URL だけの行は飛ばす）。"""
    for ln in str(desc or "").splitlines():
        s = URL_RE.sub("", ln).strip()
        if len(s) >= 6 and not _TAG_ONLY_RE.match(s):
            return s
    return ""


def label_part(cfg: dict[str, Any], label: str, sep: str = "・") -> str:
    """題に出す記号。1日1件の時は付けない（返事はスレッドで分かる）。"""
    return f"{label}{sep}" if cfg["per_day"] > 1 else ""


def build_text(cfg: dict[str, Any], label: str, t: dict, row: dict[str, Any], ctx: str, today: date, n_total: int) -> str:
    since = _dt(pending_since(row))
    days = (today - since.date()).days if since else 0
    desc = first_memo(str(t.get("description") or ""))
    lines = [
        f"【{cfg['agent_label']}：{label_part(cfg, label, '')}】答え待ち｜アイテム{cfg['item_no']}｜番号で返信".replace("：】", "】"),
        f"「{redact(t.get('content') or '', 40)}」",
        f"関係: {ctx}｜待ち{days}日",
        f"聞く理由: {reason_text(str(row.get('last_reason') or ''))}",
    ]
    if desc:
        lines.append(f"メモ: {redact(desc, 40)}")
    lines += [f"{o['no']} {o['label']}" for o in cfg["options"]]
    lines.append(f"→ このスレッドに番号か言葉で（音声OK）。{cfg['hold_after_days']}日答えが無ければ週次へ" + (f"（{label}/{n_total}）" if n_total > 1 else ""))
    return "\n".join(lines)


_KANJI = {"一": "1", "二": "2", "三": "3", "四": "4", "壱": "1", "弐": "2"}
_WORD_NO = {"いち": "1", "に": "2", "にー": "2", "さん": "3", "よん": "4", "し": "4", "最初": "1", "はじめ": "1", "一番目": "1"}
_VOICE_LABEL = {"エー": "A", "えー": "A", "ビー": "B", "びー": "B", "シー": "C", "しー": "C", "ディー": "D"}
_WORD_ACTION = (  # 上から順に見る。「まだ終わってない」を済みにしないよう、打ち消しは済みより先に残すへ
    ("drop", ("やめ", "止め", "不要", "いらない", "要らない", "削除", "消して")),
    ("defer", ("まだ", "てない", "ていない", "でない", "ません", "未完")),
    ("close", ("済み", "済んだ", "すみ", "閉じ", "とじ", "完了", "終わ", "おわ", "できた", "やった")),
    ("defer", ("残す", "のこす", "残し", "置いて", "あとで", "後で", "保留", "待って")),
)


def normalize(text: str) -> str:
    s = unicodedata.normalize("NFKC", str(text or "")).strip()
    for k, v in _VOICE_LABEL.items():
        s = s.replace(k, v)
    for k, v in _KANJI.items():
        s = s.replace(k, v)
    return s


def parse_reply(text: str, cfg: dict[str, Any], open_labels: list[str]) -> dict[str, Any]:
    """返事 → {label: 問いの記号 or ""（不明）, no: 選んだ番号 or None, free: 自由回答か}。"""
    s = normalize(text)
    up = s.upper()
    label = ""
    m = re.match(r"^\s*([A-H])\s*(?:[はの:：、,.\-\s]|番)?\s*(.*)$", up)
    if m and m.group(1) in open_labels and (m.group(2) == "" or re.match(r"^\d|^[^\x00-\x7F]", m.group(2))):
        label = m.group(1)
        s = s[m.start(2):] if m.group(2) else ""
    body = re.sub(r"[。．.!！?？\s]+$", "", s).strip()
    nos = {str(o["no"]): o for o in cfg["options"]}
    m = re.match(r"^(\d)\s*(?:番目?|番で)?(?:で|でお願いします|でOK|で進めて|です)?$", body)
    if m and m.group(1) in nos:
        return {"label": label, "no": int(m.group(1)), "free": False}
    if body in _WORD_NO and _WORD_NO[body] in nos:
        return {"label": label, "no": int(_WORD_NO[body]), "free": False}
    for action, words in _WORD_ACTION:
        if any(w in body for w in words):
            o = next((o for o in cfg["options"] if o["action"] == action), None)
            if o:
                return {"label": label, "no": o["no"], "free": False}
    return {"label": label, "no": None, "free": bool(body)}


def option_of(cfg: dict[str, Any], no: int | None) -> dict[str, Any] | None:
    return next((o for o in cfg["options"] if o["no"] == no), None)


_PAIR_RE = re.compile(r"(?<!\d)(\d{1,2})\s*(?:番)?\s*[-ー－―—:：.．、,)）→=は]?\s*([^\s,、。/／・]+)")


def parse_digest_reply(text: str, cfg: dict[str, Any], nums: list[int]) -> dict[int, int]:
    """まとめの1通への返事「1-残す 2-済み」「1-2 3 やめる」→ {問いの番号: 選んだ番号}。分からない所は入れない。
    問いが1件だけのまとめは「残す」「2」だけでもその問いへの答え。同じ問いは最初の答え。"""
    s = normalize(text)
    out: dict[int, int] = {}
    for m in _PAIR_RE.finditer(s):
        n = int(m.group(1))
        if n not in nums or n in out:
            continue
        p = parse_reply(m.group(2), cfg, [])
        if p["no"]:
            out[n] = p["no"]
    if not out and len(nums) == 1:
        p = parse_reply(s, cfg, [])
        if p["no"]:
            out[nums[0]] = p["no"]
    return out


def short_label(o: dict[str, Any]) -> str:
    """まとめに出す選択肢の言葉（「済み/閉じる」→「済み」。318 は閉じないので）。"""
    return str(o["label"]).split("/")[0]


def digest_text(cfg: dict[str, Any], lines: list[str], digest_id: str) -> str:
    """週1回のまとめの1通（#consult）。lines は「題（関係｜待ちN日）」を番号順に。"""
    item, n = str(cfg["item_no"]), len(lines)
    words = "／".join(short_label(o) for o in cfg["options"])
    ex = " ".join(f"{i}-{short_label(o)}" for i, o in zip((1, 2), (cfg["options"][1], cfg["options"][0])))
    out = [f"【{cfg['agent_label']}：週のまとめ・アイテム{item}】答え待ち {n}件",
           f"このスレッドに「番号-答え」で返信（例: {ex}）。答えは {words}（"
           + "・".join(f"{o['no']}={short_label(o)}" for o in cfg["options"]) + " の番号でも可）"]
    out += [f"{i}. {ln}" for i, ln in enumerate(lines, 1)]
    out += [f"{cfg['hold_after_days']}日答えが無い物は週次のリストへ（次のまとめには出しません）。318 は閉じません",
            f"まとめID {digest_id}"]
    return "\n".join(out)


def digest_day(cfg: dict[str, Any], now: datetime) -> bool:
    return cfg["cadence"] == "weekly" and WEEKDAYS[now.weekday()] == cfg["weekly"]["weekday"]


def answer_comment(q: dict[str, Any], at: str, *, words: str = "") -> str:
    """残す・言葉の返事を残す1行（済み・やめるは閉じる側の「【完了】本人回答…」なので作らない）。"""
    ref = str(q.get("ask_id") or q.get("ts") or "")
    if str(q.get("ref") or "").startswith("slack:"):
        ref = f"{ref} {q['ref']}".strip()
    if not words:
        return ao.answer_line("残す", at, ref)
    return ao.answer_line("言葉の返事", at, ref, redact(words, 200) or "（本文なし）")


def done_wait_answer(q: dict[str, Any], o: dict[str, Any], at: str) -> str:
    """本人が「済み・やめる」と答えたが 318 は閉じない時の1件のコメント（答えの1行＋完了確認待ちの印）。"""
    ref = str(q.get("ask_id") or q.get("ts") or "")
    if str(q.get("ref") or "").startswith("slack:"):
        ref = f"{ref} {q['ref']}".strip()
    return (f"{ao.answer_line(short_label(o), at, ref)}\n"
            f"【318】{sl.DONE_WAIT_MARK}\n閉じていません。確かめて閉じるのは寿限無です")


def post_answer_comment(deps: "Deps", tid: str, row: dict[str, Any], res: dict[str, Any]) -> None:
    """row["answer_comment"] を書く。書けなければ残して次の回にやり直し、もう同じ1行があれば書かない。"""
    line = str(row.get("answer_comment") or "")
    if not line or not deps.comment:
        return
    try:
        if deps.task_comments is None or not any(str(c.get("content") or "").strip() == line for c in deps.task_comments(tid)):
            deps.comment(tid, line)
            res["writes_todoist"] += 1
        row.pop("answer_comment", None)
    except Exception as e:  # noqa: BLE001
        res["errors"].append({"where": "watch_comment", "task_id": tid, "error": type(e).__name__})


# ---------------------------------------------------------------------------
# 実行（triage.execute から呼ぶ）
# ---------------------------------------------------------------------------


@dataclass
class Deps:
    """外への口。テストで差し替える。live でない時は使わない。"""

    dm: Any = None  # SlackDM 互換（scopes／post／history／replies）
    sb: Callable[..., Any] | None = None  # owner_decisions への書き込み
    comment: Callable[[str, str], Any] | None = None  # (task_id, content) → 【318】コメント
    task_comments: Callable[[str], list[dict]] | None = None  # 済みの照合の材料
    resolve_links: Callable[[set], dict] | None = None  # 313 の resolve_links
    close_done: Callable[[str, str], None] | None = None  # (task_id, comment) → 313 の A と同じく閉じる
    projects: dict[str, str] = field(default_factory=dict)
    w313_cfg: dict[str, Any] | None = None
    picks: Any = None  # watch_ask_lib.Picks 互換（pending(bot)／mark_delivered(ask_id, note, at)）・orca_bot の時
    sign: Callable[..., str] | None = None  # watch_ask_lib.button_url 互換（鍵が無ければ空文字）
    new_ask_id: Callable[[], str] | None = None  # テストで差し替え
    slot: dict[str, Any] | None = None  # 枠の設定（sl.load_slot）。無ければ閉じない側
    ledger_lookup: Callable[..., dict[str, Any]] | None = None  # ao.ask_ledger_lookup。無ければ台帳を引かない


def load_state(path: Path) -> dict[str, Any]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("processed", {})
            return d
    except Exception:  # noqa: BLE001
        pass
    return {"processed": {}}


def no_close(deps: "Deps") -> bool:
    """枠の決まり（todoist_318_slot.yaml の auto_close: false・12/30〜）では、本人の「済み・やめる」でも 318 からは閉じない。"""
    return deps.slot is not None and not deps.slot.get("auto_close")


def _owner_row(cfg: dict[str, Any], tid: str, q: dict[str, Any], o: dict[str, Any], run_id: str, msg_ts: str,
               *, keep_open: bool = False) -> dict[str, Any]:
    from jarvis_owner_decision_log import contract_row  # noqa: PLC0415

    payload: dict[str, Any] = {"origin": ORIGIN, "via": "slack_watch", "question": q.get("label"), "dm_ts": q.get("ts"),
                               "reply_ts": msg_ts, "run_id": run_id, "choice": o["no"]}
    if q.get("digest_id"):
        payload["digest_id"] = q["digest_id"]
    if o["action"] in ("close", "drop") and keep_open:
        payload["close_pending"] = True  # bulk を付けない＝GHA reflect は閉じない。閉じるのは寿限無
        payload.update({k: q[k] for k in ("ask_id", "ref") if q.get(k)})
    elif o["action"] in ("close", "drop"):
        payload["bulk"] = True  # cleanup reflect が拾う印（/313/bulk と同じ経路で完了にする）
        payload.update({k: q[k] for k in ("ask_id", "ref") if q.get(k)})  # 閉じる前の【完了】の参照に使う
    return contract_row(surface=ANSWER_SURFACE, action=o["action"], source="script_todoist_318_watch",
                        target_type="todoist_task", target_id=tid, employee="318", subject=f"318 DM {q.get('label')}",
                        payload=payload, idem_key=f"t318w:{tid}:{msg_ts}")


def _apply_answer(
    cfg: dict[str, Any], deps: Deps, tid: str, row: dict[str, Any], o: dict[str, Any] | None, msg: dict[str, Any],
    now: datetime, run_id: str, res: dict[str, Any],
) -> None:
    q = row["watch_ask"]
    text = str(msg.get("text") or "")
    if o is None:  # 自由回答: Todoist に残すだけ（勝手に動かさない）
        q.update(state="free", answered_at=now.isoformat(timespec="seconds"), reply_ts=msg.get("ts"))
        row.update(queue_state="answered_free", recheck_on=(now.date() + timedelta(days=HOLD_AFTER_DEFER_DAYS)).isoformat())
        res["free"] += 1
        choice = "自由回答"
    else:
        if deps.sb is None:
            raise RuntimeError("owner_decisions の書き口が無い")
        deps.sb("owner_decisions", method="POST", prefer="return=minimal",
                body=_owner_row(cfg, tid, q, o, run_id, str(msg.get("ts")), keep_open=no_close(deps)))
        res["writes_supabase"] += 1
        q.update(state="answered", answered_at=now.isoformat(timespec="seconds"), reply_ts=msg.get("ts"),
                 choice=o["no"], action=o["action"])
        ans = {"action": o["action"], "decided_at": now.isoformat(timespec="seconds"), "decision_id": f"t318w:{tid}:{msg.get('ts')}"}
        rc = (now.date() + timedelta(days=HOLD_AFTER_DEFER_DAYS)).isoformat() if o["action"] == "defer" else ""
        row.update(queue_state="answered", owner_answer=ans, recheck_on=rc)
        res["answered"] += 1
        res["by_action"][o["action"]] = res["by_action"].get(o["action"], 0) + 1
        choice = f"{o['no']} {o['label']}"
    # 済み・やめるは閉じる側（GHA reflect）が「【完了】本人回答…」の1行を書くので、ここでは重ねない
    # 閉じない決まりの時は reflect が動かないので、ここで「【本人回答】…」と【完了確認待ち】を残す
    closing = bool(o and o["action"] in ("close", "drop"))
    if deps.comment and (not closing or no_close(deps)):
        at = str(msg.get("at") or now.isoformat())
        row["answer_comment"] = (done_wait_answer(q, o, at) if closing
                                 else answer_comment(q, at, words=text if o is None else ""))
        post_answer_comment(deps, tid, row, res)
    if deps.dm is None or not q.get("ts"):
        return  # ボタン（orca_bot）の答えは押した画面が「受けました」を出す
    try:
        deps.dm.post(f"受けました：{choice}" + ("（Todoist に残しました。動かすのはラス隊長が読んでから）" if o is None else "で進めます"),
                     channel=q.get("channel") or "", thread_ts=str(q.get("ts") or ""))
        res["writes_slack"] += 1
    except Exception as e:  # noqa: BLE001
        res["errors"].append({"where": "watch_ack", "error": type(e).__name__})


def ingest(cfg: dict[str, Any], deps: Deps, hist_tasks: dict[str, Any], state: dict[str, Any], now: datetime,
           run_id: str, res: dict[str, Any]) -> bool:
    """前に出した DM の返事を取り込む。読めたら True（読めない時は保留にしない）。"""
    open_q = {tid: row["watch_ask"] for tid, row in hist_tasks.items()
              if (row.get("watch_ask") or {}).get("state") in ("asked", "hold", "weekly") and row["watch_ask"].get("ts")}
    if not open_q:
        return True
    by_ts = {str(q["ts"]): tid for tid, q in open_q.items()}
    processed: dict[str, Any] = state["processed"]
    channel = str(state.get("channel") or next((q.get("channel") for q in open_q.values() if q.get("channel")), ""))
    if not channel:
        return True
    oldest = min(str(q["ts"]) for q in open_q.values())
    try:
        msgs: list[tuple[dict[str, Any], str]] = []  # (返事, 当てる問いの ts か "")
        for m in deps.dm.history(channel, oldest):
            if str(m.get("ts")) in by_ts:
                if int(m.get("reply_count") or 0):
                    msgs += [(r, str(m["ts"])) for r in deps.dm.replies(channel, str(m["ts"]))]
                continue
            if m.get("thread_ts") and str(m.get("thread_ts")) != str(m.get("ts")):
                continue
            msgs.append((m, ""))
    except Exception as e:  # noqa: BLE001
        res["errors"].append({"where": "watch_read", "error": f"DM の返事が読めない（{type(e).__name__}: {str(e)[:60]}）。保留にしない"})
        return False
    for m, qts in sorted(msgs, key=lambda x: str(x[0].get("ts"))):
        ts = str(m.get("ts") or "")
        if not ts or ts in processed or m.get("bot_id") or str(m.get("user") or "") != cfg["dm_user"]:
            continue
        labels_open = [str(q.get("label")) for q in open_q.values() if q.get("state") == "asked"]
        p = parse_reply(str(m.get("text") or ""), cfg, labels_open)
        tid = by_ts.get(qts, "")
        if not tid and p["label"]:
            tid = next((t for t, q in open_q.items() if q.get("label") == p["label"] and q.get("state") == "asked"), "")
        if not tid:
            still = [t for t, q in open_q.items() if q.get("state") == "asked" and str(q["ts"]) < ts]
            if len(still) == 1:
                tid = still[0]
        if not tid or open_q[tid].get("state") not in ("asked", "hold", "weekly"):
            processed[ts] = "ambiguous"
            res["ambiguous"] += 1
            try:
                deps.dm.post("どの問いへの返事か分かりませんでした。問いのスレッドに番号で返信してください（「A 1」のように記号＋番号でも可）",
                             channel=channel, thread_ts="" if not qts else qts)
                res["writes_slack"] += 1
            except Exception as e:  # noqa: BLE001
                res["errors"].append({"where": "watch_ask_back", "error": type(e).__name__})
            continue
        if not p["no"] and not p["free"]:
            processed[ts] = "empty"
            continue
        try:
            _apply_answer(cfg, deps, tid, hist_tasks[tid], option_of(cfg, p["no"]), m, now, run_id, res)
            processed[ts] = tid
        except Exception as e:  # noqa: BLE001
            res["errors"].append({"where": "watch_apply", "task_id": tid, "error": f"答えを残せない（{type(e).__name__}）。次回また取り込む"})
    return True


def hold_stale(cfg: dict[str, Any], hist_tasks: dict[str, Any], now: datetime) -> int:
    n = 0
    for row in hist_tasks.values():
        q = row.get("watch_ask") or {}
        at = _dt(q.get("asked_at"))
        # 週1回（cadence: weekly）は日付で数える（月曜10:45に送った物は、次の月曜10:30の回で7日）
        age = (now.date() - at.date()).days if at and cfg.get("cadence") == "weekly" else None
        if q.get("state") in ("asked", "hold") and at and (
                age >= cfg["hold_after_days"] if age is not None else now - at >= timedelta(days=cfg["hold_after_days"])):
            q.update(state="weekly", weekly_at=now.isoformat(timespec="seconds"))
            n += 1
    return n


def pause_new_dm(cfg: dict[str, Any], hist_tasks: dict[str, Any], active_by_id: dict[str, dict],
                 now: datetime, res: dict[str, Any], previous: str = "") -> str:
    """週次へ移す前に判定。その日に超過を確認したら、その日は新規DMを止める。"""
    pending = sum((r.get("watch_ask") or {}).get("state") == "asked"
                  for tid, r in hist_tasks.items() if tid in active_by_id and r.get("queue_state") == "pending")
    paused = now.date().isoformat() if pending > cfg["max_pending"] else previous
    res["paused_on"] = paused
    return paused


def reask_stale_links(cfg: dict[str, Any], hist_tasks: dict[str, Any], now: datetime) -> int:
    """ボタンの鍵を替えた等で、links_valid_from より前に送ったリンクはもう押せない。
    答えの無い問い（送る前・聞いている・保留）を外し、待ちの古い順でまた聞く（新しい問いID・新しい署名）。"""
    cut = _dt(cfg.get("links_valid_from") or "")
    if not cut:
        return 0
    n = 0
    for row in hist_tasks.values():
        q = row.get("watch_ask") or {}
        if q.get("state") not in ("queued", "asked", "hold"):
            continue
        at = _dt(q.get("asked_at") or q.get("created_at"))
        if at and at < cut:
            row.setdefault("watch_reasked", []).append(
                {"ask_id": q.get("ask_id"), "at": now.isoformat(timespec="seconds"), "why": "リンクの鍵が替わった"})
            row.pop("watch_ask", None)
            n += 1
    return n


def precheck_done(deps: Deps, t: dict) -> dict[str, Any] | None:
    """313 週の整理の A と同じ基準で、根拠のはっきりした済みか。強い根拠の時だけ返す（読めない時は None）。"""
    if deps.w313_cfg is None or deps.task_comments is None or deps.resolve_links is None:
        return None
    import jarvis_todoist_313_weekly as w313  # noqa: PLC0415

    comments = deps.task_comments(str(t.get("id")))
    blob = "\n".join([str(t.get("description") or "")] + [str(c.get("content") or "") for c in comments])
    keys = {(k, key) for k, key, _ in w313.extract_links(blob)}
    if not keys:
        return None
    done = w313.judge_done(t, comments, deps.resolve_links(keys), deps.w313_cfg)
    if not done or done.get("level") != "strong":
        return None
    return {**done, "already_marked": sl.has_done_wait(comments, done.get("url"))}


def ask_once_cfg(deps: Deps) -> dict[str, Any]:
    return (deps.slot or {}).get("ask_once") or {"question_plan_days": 7, "ledger": {"enabled": False, "live": False, "agent": ""}}


def may_ask(deps: Deps, tid: str, ask_cfg: dict[str, Any], now: datetime, res: dict[str, Any], *, live: bool) -> bool:
    """聞く前の確認（ほかの担当の【質問予定】と質問台帳）。聞かない時は理由を res に数える。下見は台帳を引かない。"""
    comments: list[dict[str, Any]] = []

    def read(task_id: str) -> list[dict[str, Any]]:
        if deps.task_comments is None:
            raise RuntimeError("コメントの読み口が無い")
        comments[:] = deps.task_comments(task_id)
        return comments

    v = ao.gate(tid, read=read, now=now, cfg=ask_cfg, lookup=deps.ledger_lookup if live else None)
    if v["ledger"] in ("no_key", "unreadable"):
        res["ledger"][v["ledger"]] = res["ledger"].get(v["ledger"], 0) + 1
    if v["ask"]:
        if v["own_plan"]:
            res["own_plan"].append(tid)
        return True
    res["not_asked"][v["why"]] = res["not_asked"].get(v["why"], 0) + 1
    prev = v.get("previous")
    if prev and live and deps.comment and not ao.has_previous_comment(comments, prev.get("ask_id")):
        try:  # 閉じない。前の答えをタスクに残すだけ
            deps.comment(tid, ao.previous_comment(prev))
            res["writes_todoist"] += 1
        except Exception as e:  # noqa: BLE001
            res["errors"].append({"where": "watch_ledger_comment", "task_id": tid, "error": type(e).__name__})
    return False


def choose(
    cfg: dict[str, Any], deps: Deps, hist_tasks: dict[str, Any], active_by_id: dict[str, dict], asked_313: set[str],
    now: datetime, res: dict[str, Any], *, live: bool, eligible: set[str] | None = None,
) -> list[str]:
    """待ちの古い順に per_day 件。live なら先に済みの照合（313 の A）に当て、当たった物は聞かない。

    eligible（枠の中の task_id）以外は聞かない。当たった物は、auto_close なら閉じ、既定は「【完了確認待ち】」を書くだけ。
    """
    cands = [t for t in pick_candidates(hist_tasks, active_by_id, asked_313) if eligible is None or t in eligible]
    auto_close = bool((deps.slot or {}).get("auto_close"))
    res["waiting"] = len(cands)
    pending = sum((row.get("watch_ask") or {}).get("state") == "asked"
                  for tid, row in hist_tasks.items() if tid in active_by_id and row.get("queue_state") == "pending")
    if pending > cfg["max_pending"] or res.get("paused_on") == now.date().isoformat():
        print(f"318 DM見送り: 返事待ち{pending}件（上限{cfg['max_pending']}件）")
        return []
    checked = 0
    chosen: list[str] = []
    ask_cfg = ask_once_cfg(deps)
    for tid in cands:
        if len(chosen) >= cfg["per_day"]:
            break
        t = active_by_id[tid]
        if live and checked < cfg["precheck_max"]:
            checked += 1
            try:
                done = precheck_done(deps, t)
            except Exception as e:  # noqa: BLE001
                done = None
                res["errors"].append({"where": "watch_precheck", "task_id": tid, "error": type(e).__name__})
            if done and auto_close and deps.close_done:
                import jarvis_todoist_313_weekly as w313  # noqa: PLC0415

                try:
                    deps.close_done(tid, w313.close_comment(done, "318", (deps.w313_cfg or {}).get("undo_days", 7)))
                except Exception as e:  # noqa: BLE001
                    res["errors"].append({"where": "watch_close", "task_id": tid, "error": type(e).__name__})
                    continue  # 閉じられなかった物は聞かずに次回また照合する
                hist_tasks[tid].update(queue_state="closed_318", closed_by="watch_precheck",
                                       closed_at=now.isoformat(timespec="seconds"))
                res["closed"].append({"task_id": tid, "evidence": done.get("line"), "url": done.get("url")})
                continue
            if done and not auto_close and deps.comment:
                if not done.get("already_marked"):  # 同じ根拠の確認待ちは重ねない
                    try:
                        deps.comment(tid, sl.done_wait_comment("318", done))
                    except Exception as e:  # noqa: BLE001
                        res["errors"].append({"where": "watch_done_wait", "task_id": tid, "error": type(e).__name__})
                        continue  # 書けなかった物は聞かずに次回また照合する
                    res["writes_todoist"] += 1
                    res["done_wait"].append({"task_id": tid, "evidence": done.get("line"), "url": done.get("url")})
                hist_tasks[tid].update(queue_state="done_wait", done_wait_at=now.isoformat(timespec="seconds"))
                continue
        if (live or deps.task_comments is not None) and not may_ask(deps, tid, ask_cfg, now, res, live=live):
            continue
        chosen.append(tid)
    res["precheck_checked"] = checked
    return chosen


def select_and_send(
    cfg: dict[str, Any], deps: Deps, hist_tasks: dict[str, Any], active_by_id: dict[str, dict], asked_313: set[str],
    now: datetime, run_id: str, res: dict[str, Any], *, live: bool, state: dict[str, Any],
    eligible: set[str] | None = None,
) -> None:
    """slack_api の道: このプロセスが chat.postMessage で直接送る。"""
    chosen = choose(cfg, deps, hist_tasks, active_by_id, asked_313, now, res, live=live, eligible=eligible)
    for i, tid in enumerate(chosen):
        label = LABELS[i]
        t, row = active_by_id[tid], hist_tasks[tid]
        ctx = context_line(t, deps.projects, active_by_id, sl.marker_labels(deps.slot) if deps.slot else frozenset())
        text = build_text(cfg, label, t, row, ctx, now.date(), len(chosen))
        res["drafts"].append({"task_id": tid, "label": label, "text": text})
        if not live:
            continue
        if tid not in res["own_plan"]:  # 先に自分の【質問予定】を書く。書けなければ送らない
            try:
                if deps.comment is None:
                    raise RuntimeError("コメントの書き口が無い")
                deps.comment(tid, ao.plan_comment("", now))
                res["writes_todoist"] += 1
            except Exception as e:  # noqa: BLE001
                res["not_asked"]["plan_write"] = res["not_asked"].get("plan_write", 0) + 1
                res["errors"].append({"where": "watch_plan", "task_id": tid, "error": type(e).__name__})
                continue
        try:
            channel, ts = deps.dm.post(text, channel=str(state.get("channel") or ""))
        except Exception as e:  # noqa: BLE001
            res["errors"].append({"where": "watch_send", "task_id": tid, "error": f"DM を送れない（{type(e).__name__}）"})
            break  # 送れない時は残りも送らない（次回また選ぶ）
        state["channel"] = channel or state.get("channel")
        row["watch_ask"] = {"state": "asked", "label": label, "ts": ts, "channel": channel,
                            "asked_at": now.isoformat(timespec="seconds"), "run_id": run_id}
        res["sent"] += 1
        res["writes_slack"] += 1


def empty_result(mode: str) -> dict[str, Any]:
    return {"mode": mode, "unsent_dropped": 0, "reasked": 0, "sweep": {"gone": 0, "answered": 0}, "answered": 0, "by_action": {}, "free": 0, "ambiguous": 0,
            "held": 0, "closed": [], "done_wait": [], "sent": 0, "drafts": [], "waiting": 0, "precheck_checked": 0, "errors": [],
            "writes_slack": 0, "writes_todoist": 0, "writes_supabase": 0, "why_off": "",
            "not_asked": {}, "ledger": {}, "own_plan": [], "sent_skips": {}}


def counts_summary(hist_tasks: dict[str, Any]) -> dict[str, int]:
    st = [((r.get("watch_ask") or {}).get("state")) for r in hist_tasks.values()]
    return {"open": st.count("asked"), "hold_total": st.count("hold") + st.count("weekly")}


def report_line(res: dict[str, Any]) -> str:
    if not res:
        return ""
    s = res.get("summary") or {}
    head = "DM" if res["mode"] == "live" else "DM（出す予定・送っていない）"
    line = (f"{head} 聞いた{res['sent'] if res['mode'] == 'live' else len(res['drafts'])}／答え取込{res['answered']}"
            f"／返事待ち{s.get('open', 0)}／週次へ{s.get('hold_total', 0)}（今回{res['held']}）／先に閉じた{len(res['closed'])}")
    if res.get("done_wait"):
        line += f"／完了確認待ちを書いた{len(res['done_wait'])}"
    if res.get("unsent_dropped"):
        line += f"／送られず戻した{res['unsent_dropped']}"
    if res.get("reasked"):
        line += f"／リンクが古く聞き直しへ{res['reasked']}"
    if res.get("free") or res.get("ambiguous"):
        line += f"／自由回答{res['free']}・あいまい{res['ambiguous']}"
    sw = res.get("sweep") or {}
    if sw.get("gone") or sw.get("answered"):
        line += f"\n読み戻しの直し 回答済み{sw['answered']}／消えた{sw['gone']}"
    part = ao.report_part(res.get("not_asked") or {}, res.get("ledger") or {})
    if part:
        line += f"\n{part}"
    skips = res.get("sent_skips") or {}
    if skips:
        line += f"\n前回の送る直前に聞かなかった{sum(skips.values())}件（" + "・".join(f"{ao.WHY.get(k, k)}{n}" for k, n in skips.items()) + "）"
    if res.get("why_off"):
        line += f"\nDM 止め: {res['why_off']}"
    return line


def count_send_skips(outbox: dict[str, Any], sent: dict[str, Any]) -> dict[str, int]:
    """前に作った送る箱のうち、送る直前の確認で送らなかった件（理由ごと）。"""
    out: dict[str, int] = {}
    flat = [a for it in outbox.get("items") or [] for a in (it.get("asks") or [it] if it.get("kind") == "digest" else [it])]
    for it in flat:  # 週1回のまとめは1問ずつ数える
        if str(it.get("ask_id")) in sent:
            continue
        why = str((it.get("skipped_ask") or {}).get("why") or it.get("send_blocked") or "")
        if why:
            out[why] = out.get(why, 0) + 1
    return out


def retry_answer_comments(deps: Deps, hist_tasks: dict[str, Any], res: dict[str, Any]) -> None:
    """前の回に書けなかった本人の答えの1行を書き直す。"""
    for tid, row in hist_tasks.items():
        if row.get("answer_comment"):
            post_answer_comment(deps, tid, row, res)


def ingest_words(cfg: dict[str, Any], deps: Deps, hist_tasks: dict[str, Any], sent: dict[str, Any], now: datetime,
                 run_id: str, res: dict[str, Any]) -> None:
    """orca_bot: 番号にならない言葉の返事（watch_send.py replies が送った印に残した物）を答えとして受ける。番号の答えが先。"""
    for tid, row in hist_tasks.items():
        q = row.get("watch_ask") or {}
        if q.get("state") not in ACTIVE_STATES:
            continue
        mark = sent.get(str(q.get("ask_id"))) if isinstance(sent, dict) else None
        if not isinstance(mark, dict) or mark.get("reply") or not mark.get("words"):
            continue
        w = mark["words"]
        _apply_answer(cfg, deps, tid, row, None, {"ts": q.get("ask_id"), "text": w.get("text"), "at": w.get("at")}, now, run_id, res)


# ---------------------------------------------------------------------------
# orca_bot: 送るのはボット（ラス隊長）自身の Slack アプリ（orca slack post）。答えはボタン → watch_ask_picks
#   318 の定時（launchd・AI なし）は問いのカードを作って watch_outbox.json に置くだけ。
#   ラス隊長の Orca 定時（jarvis_todoist_318_watch_send.py check／send）が送り、watch_sent.json に印を付ける。
#   翌朝の 318 が watch_sent.json と watch_ask_picks を読み、答えを owner_decisions → reflect へ。
#   DM のスレッドに番号・言葉で返した時は、ラス隊長の送信の回が `watch_send.py replies` で読み、同じ表に入れる（道は1本）。
#   ボタンの鍵を替えた時は config の links_valid_from を替えた時刻にする。それより前に送った答えの無い問いは聞き直す。
# ---------------------------------------------------------------------------

OUTBOX_NAME = "watch_outbox.json"
ASK_ID_RE = re.compile(r"^wa-[0-9a-f]{16}$")
SENT_NAME = "watch_sent.json"


def build_card(cfg: dict[str, Any], label: str, ask_id: str, t: dict, row: dict[str, Any], ctx: str, today: date,
               sign: Callable[..., str]) -> dict[str, Any]:
    """watch_ask_post.py と同じ形のカード。通知に出る題と本文は Watch 向けに短く（約80字）、詳しくは薄字の欄へ。"""
    since = _dt(pending_since(row))
    days = (today - since.date()).days if since else 0
    item = str(cfg["item_no"])
    memo = first_memo(str(t.get("description") or ""))
    detail = [f"関係: {ctx}｜待ち{days}日", f"聞く理由: {reason_text(str(row.get('last_reason') or ''))}"]
    if memo:
        detail.append(f"メモ: {redact(memo, 40)}")
    detail += ["→ 番号か言葉で返信（音声でOK）",
               f"{cfg['hold_after_days']}日答えが無ければ週次へ",
               f"問いID {ask_id}"]
    return {
        "title": f"【{cfg['agent_label']}：{label_part(cfg, label)}アイテム{item}】{redact(t.get('content') or '', 20)}",
        "subtitle": "\n".join(f"{o['no']} {o['label']}" for o in cfg["options"]),
        "blocks": [{"type": "text", "text": "\n".join(detail), "muted": True}],
    }


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def reconcile_sent(cfg: dict[str, Any], hist_tasks: dict[str, Any], sent: dict[str, Any], now: datetime,
                   res: dict[str, Any]) -> None:
    """作った問い（queued）に送った印があれば asked、期限内に送られなかった物は外して次の回にまた選ぶ。"""
    for row in hist_tasks.values():
        q = row.get("watch_ask") or {}
        if q.get("state") != "queued":
            continue
        mark = sent.get(str(q.get("ask_id"))) if isinstance(sent, dict) else None
        if isinstance(mark, dict) and mark.get("sent_at"):
            q.update(state="asked", asked_at=str(mark["sent_at"]), ref=str(mark.get("ref") or ""))
            continue
        at = _dt(q.get("created_at"))
        if not at or now - at >= timedelta(hours=cfg["send_within_hours"]):
            row.pop("watch_ask", None)
            res["unsent_dropped"] += 1


def ingest_picks(cfg: dict[str, Any], deps: Deps, hist_tasks: dict[str, Any], now: datetime, run_id: str,
                 res: dict[str, Any]) -> bool:
    """watch_ask_picks（bot=bot_code）の未届けを取り込む。読めなければ False（保留にしない）。"""
    try:
        rows = deps.picks.pending(cfg["bot_code"])
    except Exception as e:  # noqa: BLE001
        res["errors"].append({"where": "watch_picks", "error": f"答えの表が読めない（{type(e).__name__}）。保留にしない"})
        return False
    by_ask = {str((r.get("watch_ask") or {}).get("ask_id")): tid for tid, r in hist_tasks.items()
              if (r.get("watch_ask") or {}).get("ask_id")}
    for p in rows:
        aid = str(p.get("ask_id") or "")
        tid = by_ask.get(aid, "")
        q = (hist_tasks.get(tid) or {}).get("watch_ask") or {}
        note = ""
        if not tid:
            note = "318: 問いが見つからない"
        elif q.get("state") not in ACTIVE_STATES:
            note = "318: もう答えを受けている"
        else:
            o = option_of(cfg, int(p.get("choice") or 0))
            if o is None:
                note = "318: 選択肢の番号が合わない"
            else:
                try:
                    _apply_answer(cfg, deps, tid, hist_tasks[tid], o, {"ts": aid, "text": str(o["no"]), "at": p.get("picked_at")},
                                  now, run_id, res)
                    note = f"318: {o['action']}"
                except Exception as e:  # noqa: BLE001
                    res["errors"].append({"where": "watch_apply", "task_id": tid,
                                          "error": f"答えを残せない（{type(e).__name__}）。次回また取り込む"})
                    continue
        try:
            deps.picks.mark_delivered(aid, note, now.isoformat(timespec="seconds"))
        except Exception as e:  # noqa: BLE001
            res["errors"].append({"where": "watch_picks_mark", "error": type(e).__name__})
    return True


def queue_cards(
    cfg: dict[str, Any], deps: Deps, hist_tasks: dict[str, Any], active_by_id: dict[str, dict], chosen: list[str],
    now: datetime, run_id: str, res: dict[str, Any], *, live: bool, new_ask_id: Callable[[], str],
) -> list[dict[str, Any]]:
    """選んだ件のカードを作る。live なら履歴を queued にして、送る箱（outbox）の中身を返す。"""
    out = []
    for i, tid in enumerate(chosen):
        label = LABELS[i]
        t, row = active_by_id[tid], hist_tasks[tid]
        aid = new_ask_id()
        sign = deps.sign if live and deps.sign else (lambda *a: "https://example.invalid/下見")  # 下見は署名しない
        ctx = context_line(t, deps.projects, active_by_id, sl.marker_labels(deps.slot) if deps.slot else frozenset())
        card = build_card(cfg, label, aid, t, row, ctx, now.date(), sign)
        res["drafts"].append({"task_id": tid, "label": label, "text": card_text(card)})
        if not live:
            continue
        row["watch_ask"] = {"state": "queued", "label": label, "ask_id": aid, "created_at": now.isoformat(timespec="seconds"),
                            "run_id": run_id}
        out.append({"ask_id": aid, "task_id": tid, "label": label, "to": f"user:{cfg['dm_user']}", "card": card,
                    "created_at": now.isoformat(timespec="seconds"), "run_id": run_id})
        res["sent"] += 1  # orca_bot では「送る箱に入れた」数
    return out


def queue_digest(
    cfg: dict[str, Any], deps: Deps, hist_tasks: dict[str, Any], active_by_id: dict[str, dict], chosen: list[str],
    now: datetime, run_id: str, res: dict[str, Any], *, live: bool, new_ask_id: Callable[[], str],
) -> list[dict[str, Any]]:
    """週1回のまとめ: 選んだ件を1通にする。問いID は1件ずつ（答えの表・取り込みは今のまま）。送る箱には1つだけ。"""
    if not chosen:
        return []
    digest_id = "wd-" + new_ask_id().removeprefix("wa-")
    asks, lines = [], []
    for n, tid in enumerate(chosen, 1):
        t, row = active_by_id[tid], hist_tasks[tid]
        since = _dt(pending_since(row))
        days = (now.date() - since.date()).days if since else 0
        ctx = context_line(t, deps.projects, active_by_id, sl.marker_labels(deps.slot) if deps.slot else frozenset())
        line = f"{redact(t.get('content') or '', 30)}（{ctx}｜待ち{days}日）" if ctx else f"{redact(t.get('content') or '', 30)}（待ち{days}日）"
        aid = new_ask_id()
        lines.append(line)
        asks.append({"ask_id": aid, "task_id": tid, "num": n, "line": line})
        if live:
            row["watch_ask"] = {"state": "queued", "label": str(n), "ask_id": aid, "digest_id": digest_id,
                                "created_at": now.isoformat(timespec="seconds"), "run_id": run_id}
    text = digest_text(cfg, lines, digest_id)
    res["drafts"].append({"task_id": ",".join(chosen), "label": "まとめ", "text": text})
    if not live:
        return []
    res["sent"] += len(asks)  # 「送る箱に入れた」問いの数
    return [{"kind": "digest", "digest_id": digest_id, "label": "まとめ", "to": cfg["weekly"]["to"], "asks": asks,
             "created_at": now.isoformat(timespec="seconds"), "run_id": run_id}]


def card_text(card: dict[str, Any]) -> str:
    """下書き用（署名は伏せる）。"""
    lines = [card["title"], card["subtitle"]]
    for b in card.get("blocks") or []:
        if b.get("type") == "text":
            lines.append(b["text"])
        elif b.get("type") == "links":
            lines.append("［ボタン］" + "・".join(x["label"] for x in b["links"]))
    return "\n".join(lines)
