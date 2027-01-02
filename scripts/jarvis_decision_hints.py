#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ボタンで聞く前に、似た過去の判断（owner_decisions）を引いて選択肢へ効かせる（AI を呼ばない）。

  python3 scripts/jarvis_decision_hints.py --subject '<聞く事項>' [--keywords a,b] \
      [--employee <ボット名>] [--options '案1,案2'] [--limit 5] [--json]

やること（文字の重なりで探すだけ。読むだけで書かない）:
  1. owner_decisions から似た過去の判断を引く（scope=standing を先に・取消／失効は除く・新しい順）。
     アイテムの答え（orca_item）は「問い・出した選択肢・選んだ答え」に分けて見る。
  2. 出し方の案:
     - 同じ種類の standing がある → 聞かずにそれに従って進め、事後報告
     - once で同じ選択が2回以上 → その選択を --recommended にし、先頭へ
     - 本人がボタン外の文で答えた → 次回の選択肢に足す候補
     - 出したのに選ばれなかった選択肢 → 外すか後ろへ
     - --comment に「前回の判断」1行（理由は本人が述べた時だけ。AI で補作しない）
     - 選択肢は多くても4つ（iPhone で1画面）。おすすめは1つ、ほかは自由記述で受ける。
       --options が無ければ、過去に選ばれた答え（多い順）とボタン外の答えから最大4つを出す
  3. 置き換え済みの答え（ミッションは論点ごとの古い版、ほかは同じ問いの前の答え）は、取り消しを見る前に候補から外す。
     今の版を取り消しても、古い答えは戻らない。
  4. 同じアイテムに後から別の問いの答えがある判断は「確かめてから使う」。「聞かずに進める」には使わない。
     おすすめ・並べ替え・回数には使い、おすすめになった時は option_notes で「同じ件で後から別の答えあり」を添える。
  5. 読めなかった時は status=read_error（0件＝no_match と区別する）。基準なしとして扱わない。

終了コード: 0 = 読めた（0件を含む）・2 = 判断ログを読めなかった。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

JST = timezone(timedelta(hours=9))

# 松野さんが判断する入口（メールの triage などは件名が別物なので既定では見ない）
OWNER_SURFACES = (
    "orca_item", "orca_chat", "slack", "slack_feedback", "slide_rule", "rule_review",
    "uiux_rule", "uiux_plan", "voice_correction", "zaim_category", "loopware_review",
)
# 候補には出さず、前の答えが置き換わったかを見るためだけに読む入口
JUDGE_SURFACES = ("slack_watch", "slack_dm", "commute_voice")
# 取消・失効・未判断として除く印
REVOKE_ACTIONS = {"revoke", "revoked", "cancel", "withdraw", "retract", "unseen", "hesitated"}
REVOKE_KEYS = ("revoked", "revoked_at", "withdrawn", "superseded_by", "cancelled", "canceled", "invalid")
EXPIRE_KEYS = ("expires_at", "valid_until", "until")
NOT_RULE_SCOPE = ("提案", "検討中", "見送り", "未判断", "取消", "失効")

_REC_RE = re.compile(r"\s*[\(（]\s*(recommended|おすすめ|推奨)\s*[\)）]\s*$", re.I)
_OPT_RE = re.compile(r"^\s*[-・*]\s+(.+?)\s*$")
_Q_RE = re.compile(r"^\s*(?:\d+[\.．、)]|[①-⑳])?\s*(.+?[?？])\s*$")
_HIRA_RE = re.compile(r"[ぁ-ゖー、。・「」『』（）()\s\[\]【】：:，,．.!！?？→/／~〜\-*#`|]+")


def norm_label(s: str) -> str:
    s = (s or "").strip()
    while True:
        t = _REC_RE.sub("", s).strip().strip("。").strip()
        if t == s:
            return t
        s = t


def parse_time(iso: str) -> datetime | None:
    """Supabase の時刻（小数秒の桁がまちまち）を読む。Python 3.9 でも通る形にそろえる。"""
    s = str(iso or "").strip().replace("Z", "+00:00")
    m = re.match(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})(?:\.(\d+))?([+-]\d{2}:?\d{2})?$", s)
    if not m:
        try:
            d = datetime.fromisoformat(s[:10])
        except ValueError:
            return None
        return d.replace(tzinfo=JST)
    frac = (m.group(2) or "0")[:6].ljust(6, "0")
    tz = m.group(3) or "+09:00"
    if ":" not in tz:
        tz = tz[:3] + ":" + tz[3:]
    return datetime.fromisoformat(f"{m.group(1).replace(' ', 'T')}.{frac}{tz}")


def grams(text: str) -> set[str]:
    """ひらがな・記号で切り、漢字カタカナ英数のかたまりから2文字ずつ（1文字のかたまりはそのまま）。"""
    out: set[str] = set()
    for seg in _HIRA_RE.split((text or "").lower()):
        if not seg:
            continue
        if len(seg) == 1:
            out.add(seg)
            continue
        out.update(seg[i:i + 2] for i in range(len(seg) - 1))
    return out


def coverage(query: set[str], text: set[str], idf: dict[str, float] | None = None) -> float:
    """聞く事項の語のうち、過去の判断に出てくる割合（よく出る語は軽く数える）。"""
    if not query:
        return 0.0
    w = (lambda g: idf.get(g, 1.0)) if idf else (lambda g: 1.0)
    total = sum(w(g) for g in query)
    return sum(w(g) for g in query & text) / total if total else 0.0


def idf_of(docs: list[set[str]]) -> dict[str, float]:
    import math
    n = max(1, len(docs))
    df: Counter[str] = Counter()
    for d in docs:
        df.update(d)
    return {g: math.log((n + 1) / (c + 1)) + 1.0 for g, c in df.items()}


# ---------------------------------------------------------------------------
# 行を「判断の単位」にほどく
# ---------------------------------------------------------------------------

@dataclass
class Unit:
    row_id: int
    decided_at: str
    surface: str
    employee: str | None
    subject: str            # アイテム題・事項
    question: str | None    # アイテムの問い（あれば）
    options: list[str]      # 出した選択肢（ラベル）
    recommended: str | None
    answer: str             # 本人の答え（言葉そのまま）
    kind: str               # button / free_text / chat
    scope: str | None       # standing / once / None
    reason: str | None      # 本人が述べた理由（note）。アイテムの自由記述は答えと同じなので持たない
    target: str | None
    confirm_first: bool = False  # 同じアイテムに、後から別の問いの答えがある。「聞かずに進める」には使わない
    score: float = 0.0
    topic: float = 0.0      # 問い・事項との重なり（選択肢の分析に使うのはここが高い物だけ）
    why: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        d = {k: getattr(self, k) for k in (
            "row_id", "decided_at", "surface", "employee", "subject", "question", "options",
            "recommended", "answer", "kind", "scope", "reason", "target", "confirm_first")}
        d["score"] = round(self.score, 3)
        return d


def parse_questions(proposal: str | None) -> list[dict[str, Any]]:
    """ボットの問い（comment 本文）から「問い → 選択肢」を拾う。"""
    out: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    last_q: str | None = None
    for line in (proposal or "").splitlines():
        m = _OPT_RE.match(line)
        if m and (cur is not None or last_q):
            if cur is None:
                cur = {"question": last_q, "options": [], "recommended": None}
                out.append(cur)
            raw = m.group(1)
            lab = norm_label(raw)
            if lab:
                cur["options"].append(lab)
                if _REC_RE.search(raw):
                    cur["recommended"] = lab
            continue
        if not line.strip():
            continue
        q = _Q_RE.match(line)
        last_q = q.group(1).strip().lstrip("*").strip() if q else None
        cur = None
    return [q for q in out if q["options"]]


def split_answers(final_text: str) -> list[tuple[str | None, str]]:
    lines = [ln.strip() for ln in (final_text or "").splitlines() if ln.strip()]
    if lines and all("→" in ln for ln in lines):
        return [(ln.rsplit("→", 1)[0].strip(), ln.rsplit("→", 1)[1].strip()) for ln in lines]
    return [(None, (final_text or "").strip())]


def _scope(row: dict[str, Any]) -> str | None:
    pl = row.get("payload") or {}
    s = str(pl.get("scope") or "").strip()
    raw = str(pl.get("scope_raw") or "")
    if raw.startswith(NOT_RULE_SCOPE):
        return None
    if s in ("standing", "always"):
        return "standing"
    if s == "once":
        return "once"
    if row.get("action") == "standing_rule":
        return "standing"
    return None


def revoked_ids(rows: list[dict[str, Any]]) -> set[int]:
    """取り消しの行（action=revoke・payload.revokes）が指している、元の判断の ID。"""
    ids = {str((r.get("payload") or {}).get("revokes") or "") for r in rows if r.get("action") == "revoke"}
    return {int(x) for x in ids if x.isdigit()}


def is_dead(row: dict[str, Any], now: datetime) -> bool:
    """取消・失効・開始前・未判断の行なら True。"""
    pl = row.get("payload") or {}
    if str(row.get("action") or "") in REVOKE_ACTIONS or pl.get("outcome") == "none":
        return True
    if any(pl.get(k) for k in REVOKE_KEYS):
        return True
    start = parse_time(str(pl["valid_from"])) if pl.get("valid_from") else None
    if start is not None and start > now:
        return True  # 使い始める日の前
    for k in EXPIRE_KEYS:
        v = pl.get(k)
        if v:
            t = parse_time(str(v))
            if t is not None and t < now:
                return True
    return False


# ここから「置き換え済み」「確かめてから使う」の決め方は、寿限無の照会の SQL（jugemu_private.v_decision_state・アイテム865）と同じにする
_ANSWER_ACTIONS = {"answer", "decide", "decision", "approval", "rejection", "correction", "standing_rule", "adopt", "rule_accept", "rule_once", "rule_reject"}
_TAKE_BACK_ACTIONS = {"revoke", "revoked", "cancel", "withdraw", "retract", "undone", "rule_revert"}
_NO_ANSWER_ACTIONS = {"unseen", "skip", "hesitated", "snoozed", "defer", "reschedule"}


def _norm_text(text: Any) -> str:
    """おすすめの印・記号・空白・全角半角の違いを無くす。"""
    bare = "\n".join(_REC_RE.sub("", ln) for ln in str(text or "").splitlines())
    return "".join(c for c in unicodedata.normalize("NFKC", bare).lower() if c.isalnum())


def _target(row: dict[str, Any]) -> tuple[str, str]:
    default = "item" if row.get("surface") == "orca_item" else ""
    return str(row.get("target_type") or default), str(row.get("target_id") or "-")


def _case_key(row: dict[str, Any]) -> tuple[Any, ...]:
    """同じ件の印。ミッションは論点の鍵だけで決める。アイテムは問いの文まで見る。"""
    kind, target = _target(row)
    if kind == "mission" and target != "-":
        return ("mission", target)
    return (kind, target, _norm_text(row.get("subject")) or f"id{row.get('id')}",
            _norm_text(row.get("ai_proposal")) if row.get("surface") == "orca_item" else None)


def _answer_kind(row: dict[str, Any]) -> str | None:
    from jarvis_owner_decision_log import answer_kind
    if _target(row)[0] == "mission":
        return None
    return (row.get("payload") or {}).get("answer_kind") or answer_kind(row.get("final_text"))


def _replaces_older(row: dict[str, Any]) -> bool:
    """同じ件の前の答えを打ち消す行か。取り消し・保留・未回答も打ち消す。提案・コメント・「もう一回出して」は打ち消さない。"""
    action, pl = str(row.get("action") or ""), row.get("payload") or {}
    if action in _TAKE_BACK_ACTIONS or any(pl.get(k) for k in REVOKE_KEYS):
        return True
    if str(pl.get("scope_raw") or "").startswith(("提案", "検討中", "見送り", "未判断")):
        return False
    if action in _NO_ANSWER_ACTIONS or pl.get("outcome") == "none":
        return True
    return action in _ANSWER_ACTIONS and pl.get("decided_by") != "bot" and _answer_kind(row) != "show_again"


def _order(row: dict[str, Any]) -> tuple[float, int]:
    return (-_neg_time(str(row.get("decided_at") or "")), int(row.get("id") or 0))


def superseded_ids(rows: list[dict[str, Any]]) -> set[int]:
    """置き換え済みの行の ID。取り消しの判定より先に外す（今の版を取り消しても、古い版を戻さない）。"""
    newest: dict[tuple[Any, ...], tuple[float, int]] = {}
    for r in rows:
        if _replaces_older(r):
            k = _case_key(r)
            newest[k] = max(newest.get(k, _order(r)), _order(r))
    out = {int(r.get("id") or 0) for r in rows if _order(r) < newest.get(_case_key(r), _order(r))}
    # 後の行が「前の版はこれ」と ID で指した行
    for r in rows:
        if r.get("action") in ("comment", "revoke"):
            continue
        pl = r.get("payload") or {}
        m = re.search(r"直した行=(\d+)", str(pl.get("origin") or ""))
        old = str(pl.get("prev_id") or (m.group(1) if m else ""))
        if old.isdigit() and int(old) != int(r.get("id") or 0):
            out.add(int(old))
    return out


def confirm_first_ids(rows: list[dict[str, Any]]) -> set[int]:
    """同じアイテムに、後から別の問いの答え（か取り消し）がある行の ID。

    「マージしてよい」のような操作の答え・コメント・提案は、後の答えに数えない。"""
    by_item: dict[str, list[tuple[tuple[float, int], tuple[Any, ...]]]] = defaultdict(list)
    for r in rows:
        kind, target = _target(r)
        if kind == "item" and target != "-" and _replaces_older(r) and not _answer_kind(r):
            by_item[target].append((_order(r), _case_key(r)))
    return {at[1] for g in by_item.values() for at, q in g if any(at2 > at and q2 != q for at2, q2 in g)}


def units_of(row: dict[str, Any]) -> list[Unit]:
    pl = row.get("payload") or {}
    base = dict(
        row_id=int(row.get("id") or 0), decided_at=str(row.get("decided_at") or ""),
        surface=str(row.get("surface") or ""), employee=row.get("employee"),
        subject=str(row.get("subject") or ""), scope=_scope(row), target=row.get("target_id"),
    )
    final = str(row.get("final_text") or "").strip()
    if not final:
        return []
    if row.get("surface") != "orca_item":
        return [Unit(**base, question=None, options=[], recommended=None, answer=final, kind="chat",
                     reason=(row.get("note") or None) if row.get("note") != final else None)]
    if row.get("action") == "skip":
        return []
    qs = parse_questions(row.get("ai_proposal"))
    out: list[Unit] = []
    for i, (q_text, ans) in enumerate(split_answers(final)):
        q = None
        if q_text:
            q = next((x for x in qs if x["question"] and (x["question"] == q_text or q_text in x["question"])), None)
        elif len(qs) == 1:
            q = qs[0]
        opts = list(q["options"]) if q else []
        kind = "button" if opts and norm_label(ans) in opts else "free_text"
        if not opts and pl.get("kind") == "button":
            kind = "button"
        out.append(Unit(**base, question=q_text or (q["question"] if q else None), options=opts,
                        recommended=q["recommended"] if q else None, answer=ans, kind=kind, reason=None))
    return out


# ---------------------------------------------------------------------------
# 探す
# ---------------------------------------------------------------------------

def _unit_text(u: Unit) -> str:
    return " ".join(x for x in (u.question, u.subject) if x)


def score_unit(u: Unit, subj_g: set[str], keywords: list[str], employee: str | None,
               idf: dict[str, float] | None = None) -> float:
    text = _unit_text(u)
    s = coverage(subj_g, grams(text), idf)
    u.topic = s
    # 答えの言葉にだけ重なる時は少し低く見る
    s = max(s, 0.7 * coverage(subj_g, grams(u.answer), idf))
    if keywords:
        hay = f"{text}\n{u.answer}\n{' '.join(u.options)}".lower()
        hits = sum(1 for k in keywords if k.lower() in hay)
        s = 0.5 * s + 0.5 * (hits / len(keywords))
        u.why.append(f"keywords {hits}/{len(keywords)}")
    if employee and u.employee and (employee in u.employee or u.employee.startswith(employee)):
        s += 0.05
    return s


def find_similar(rows: list[dict[str, Any]], subject: str, keywords: list[str], *,
                 employee: str | None = None, min_score: float = 0.34,
                 now: datetime | None = None) -> list[Unit]:
    now = now or datetime.now(JST)
    sg = grams(subject)
    # 先に今の版を決めて置き換え済みを外し、それから取り消し・失効を見る
    gone = superseded_ids(rows) | revoked_ids(rows)
    unsure = confirm_first_ids(rows)
    live = [u for r in rows
            if not r.get("judge_only") and int(r.get("id") or 0) not in gone and not is_dead(r, now) for u in units_of(r)]
    for u in live:
        u.confirm_first = u.row_id in unsure
    idf = idf_of([grams(_unit_text(u)) | grams(u.answer) for u in live])
    found: list[Unit] = []
    for u in live:
        u.score = score_unit(u, sg, keywords, employee, idf)
        if u.score >= min_score:
            found.append(u)
    # 同じ日・同じ答え（チャットで1行・アイテムでも1行など）は1つにする。選択肢の分かる方と standing の印を残す
    best: dict[tuple[str, str], Unit] = {}
    for u in found:
        key = (u.decided_at[:10], norm_label(u.answer))
        cur = best.get(key)
        if cur is None:
            best[key] = u
            continue
        keep, drop = (u, cur) if (bool(u.options), u.score) > (bool(cur.options), cur.score) else (cur, u)
        if drop.scope == "standing" and not drop.confirm_first:
            keep.scope, keep.confirm_first = "standing", False  # そのまま使える「次回も」の行がある
        elif drop.scope != "standing" or keep.confirm_first:
            keep.scope = keep.scope or drop.scope
        keep.reason = keep.reason or drop.reason
        best[key] = keep
    found = list(best.values())
    # standing を先に、その中は新しい順（似ている度合いは閾値で足切り済み）
    found.sort(key=lambda u: (u.scope != "standing", _neg_time(u.decided_at), -u.score))
    return found


def _neg_time(iso: str) -> float:
    t = parse_time(iso)
    return -t.timestamp() if t else 0.0


# ---------------------------------------------------------------------------
# 出し方の案
# ---------------------------------------------------------------------------

def _md(iso: str) -> str:
    t = parse_time(iso)
    if t is None:
        return iso[:10]
    d = t.astimezone(JST)
    return f"{d.month}/{d.day}"


def _clip(s: str, n: int = 60) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _is_question_back(s: str) -> bool:
    t = s.strip()
    return t.endswith(("?", "？")) or any(w in t for w in ("教えて", "聞いて", "確かめて", "見せて"))


def comment_line(u: Unit) -> str:
    if u.kind == "button":
        line = f"前回の判断: {_md(u.decided_at)} 「{_clip(norm_label(u.answer), 40)}」を選択"
    else:
        line = f"前回の判断: {_md(u.decided_at)}『{_clip(u.answer, 60)}』"
    if u.scope == "standing":
        line += "（次回も）"
    if u.confirm_first:
        line += f"。{LATER_NOTE}"
    if u.reason:
        line += f"。理由（本人）:『{_clip(u.reason, 50)}』"
    return line


STRONG_SCORE = 0.55
LATER_NOTE = "同じ件で後から別の答えあり"
MAX_OPTIONS = 4  # 選択肢は2〜3個が基本、多くても4個（2026-12-08 松野さん）


def build_hints(units: list[Unit], *, options: list[str] | None = None,
                strong_score: float = STRONG_SCORE) -> dict[str, Any]:
    out: dict[str, Any] = {"standing": None, "recommended": None, "add_options": [],
                           "demote_options": [], "ordered_options": None, "dropped_options": [],
                           "recommended_label": None, "comment": None, "confirm_first": None, "option_notes": {}, "advice": []}
    if not units:
        return out
    # 「聞かずに進める」「おすすめ」「外す」は、同じ種類と言えるほど重なる物だけで決める
    strong = [u for u in units if u.score >= strong_score]
    standing = [u for u in strong if u.scope == "standing" and not u.confirm_first]
    unsure = [u for u in strong if u.scope == "standing" and u.confirm_first]
    if unsure and not standing:
        u = unsure[0]
        out["confirm_first"] = u.as_dict()
        out["advice"].append(f"前に「次回も」と決めている（{_md(u.decided_at)}『{_clip(u.answer, 50)}』）が、{LATER_NOTE}。聞かずに進めず、今も有効か確かめる。")
    if standing:
        s = standing[0]
        out["standing"] = s.as_dict()
        out["advice"].append(
            f"standing の判断あり（{_md(s.decided_at)}『{_clip(s.answer, 50)}』）→ 聞かずにそれに従って進め、事後報告で足りる。"
            "事情が前回と違う時だけ聞く。")

    once = [u for u in strong if u.scope != "standing" and u.kind == "button"]
    picks = Counter(norm_label(u.answer) for u in once)
    if picks:
        lab, n = picks.most_common(1)[0]
        if n >= 2 and n > sum(picks.values()) / 2:
            out["recommended"] = {"label": lab, "times": n, "of": sum(picks.values())}
            out["advice"].append(f"同じ選択が {n}/{sum(picks.values())} 回 →「{lab}」を --recommended にし、先頭へ。")

    chosen = {norm_label(u.answer) for u in units if u.kind == "button"}
    free = []
    for u in strong:
        lab = norm_label(u.answer)
        if u.kind != "free_text" or _is_question_back(lab) or not (4 <= len(lab) <= 40):
            continue
        if lab not in free and lab not in chosen:
            free.append(lab)
    out["add_options"] = free[:3]
    if free:
        out["advice"].append("前に本人がボタン外の文で答えた → 次の選択肢に足す候補: " + " / ".join(f"「{x}」" for x in free[:3]))

    offered: Counter[str] = Counter()
    for u in strong:
        if u.kind in ("button", "free_text") and u.options:
            for o in u.options:
                if o != norm_label(u.answer):
                    offered[o] += 1
    all_chosen = {norm_label(u.answer) for u in strong}
    demote = [o for o, _ in offered.most_common() if o not in all_chosen]
    out["demote_options"] = demote[:5]
    if demote:
        out["advice"].append("出したが選ばれなかった → 外すか後ろへ: " + " / ".join(f"「{x}」" for x in demote[:5]))

    rec = (out["recommended"] or {}).get("label")
    if options:
        first = [o for o in options if rec and norm_label(o) == rec]
        last = [o for o in options if norm_label(o) in demote and o not in first]
        mid = [o for o in options if o not in first and o not in last]
        extra = [x for x in free[:2] if x not in {norm_label(o) for o in options}]
        # 多くても4つ（iPhone で1画面）。あふれたら選ばれなかった物から落とす。残りは自由記述で受ける
        out["ordered_options"] = (first + mid + extra + last)[:MAX_OPTIONS]
        out["dropped_options"] = (first + mid + extra + last)[MAX_OPTIONS:]
    else:
        # 聞く選択肢をまだ決めていない時：過去に選ばれた答え（多い順・新しい順）＋ボタン外の答えから最大4つ
        seen: list[str] = []
        for lab, _ in picks.most_common():
            if lab not in seen:
                seen.append(lab)
        for x in free:
            if x not in seen:
                seen.append(x)
        if rec and rec in seen:
            seen.remove(rec)
            seen.insert(0, rec)
        out["ordered_options"] = seen[:MAX_OPTIONS] or None
    if out["ordered_options"]:
        out["recommended_label"] = rec or out["ordered_options"][0]
        top = norm_label(out["recommended_label"])
        # おすすめの元になった答えに「確かめてから使う」が混ざる時は、選択肢の説明に添える
        if any(u.confirm_first and norm_label(u.answer) == top for u in strong):
            out["option_notes"][out["recommended_label"]] = LATER_NOTE
            out["advice"].append(f"おすすめ「{out['recommended_label']}」の説明に「{LATER_NOTE}」と添える。")

    out["comment"] = comment_line(strong[0] if strong else units[0])
    return out


# ---------------------------------------------------------------------------
# 読む
# ---------------------------------------------------------------------------

Fetcher = Callable[[int, bool], list[dict[str, Any]]]


def fetch_rows(days: int, all_surfaces: bool) -> list[dict[str, Any]]:
    from jarvis_owner_decision_log import _load_env_file, supabase_client, without_undone
    _load_env_file()
    sb = supabase_client()
    if sb is None:
        raise RuntimeError("supabase の接続設定が無い")
    since = (datetime.now(JST) - timedelta(days=days)).isoformat()
    cols = "id,decided_at,surface,action,employee,subject,ai_proposal,final_text,note,target_type,target_id,payload"
    rows: list[dict[str, Any]] = []
    start = 0
    while True:
        q = sb.table("owner_decisions").select(cols).gte("decided_at", since)
        if not all_surfaces:
            q = q.in_("surface", list(OWNER_SURFACES + JUDGE_SURFACES))
        part = q.order("id", desc=True).range(start, start + 999).execute().data or []
        rows.extend(part if all_surfaces else [{**r, "judge_only": True} if r.get("surface") in JUDGE_SURFACES else r for r in part])
        if len(part) < 1000:
            # 取り消された押下と、その取り消しの行は手がかりに使わない（KPI ボード・アイテム592）
            return without_undone(rows)
        start += 1000


def run(args: argparse.Namespace, fetch: Fetcher | None = None) -> tuple[dict[str, Any], int]:
    keywords = [k.strip() for k in (args.keywords or "").split(",") if k.strip()]
    options = [o.strip() for o in (args.options or "").split(",") if o.strip()] or None
    res: dict[str, Any] = {"subject": args.subject, "keywords": keywords}
    try:
        rows = (fetch or fetch_rows)(args.days, args.all_surfaces)
    except Exception as exc:  # noqa: BLE001 — 読めなかったことを明示する
        res.update(status="read_error", error=str(exc)[:200], matches=[],
                   text="判断ログを読めなかった（0件ではない）。基準なしとして扱わず、ふつうに選択肢を出して聞く。")
        return res, 2
    units = find_similar(rows, args.subject, keywords, employee=args.employee, min_score=args.min_score)
    hints = build_hints(units, options=options)
    res.update(status="ok" if units else "no_match", rows_read=len(rows),
               matches=[u.as_dict() for u in units[: args.limit]], hints=hints)
    res["text"] = render_text(units[: args.limit], hints, len(rows))
    return res, 0


def render_text(units: list[Unit], hints: dict[str, Any], n_rows: int) -> str:
    if not units:
        return f"似た過去の判断は0件（判断ログ {n_rows} 行を読んだ）。ふつうに選択肢を出して聞く。"
    lines = [comment_line(u) for u in units[:3]]
    lines += [f"案: {a}" for a in hints.get("advice") or []]
    if hints.get("ordered_options"):
        rec = hints.get("recommended_label")
        notes = hints.get("option_notes") or {}
        opts = [f"{o}（おすすめ{'・' + notes[rec] if rec in notes else ''}）" if norm_label(o) == rec else o for o in hints["ordered_options"]]
        lines.append(f"選択肢（最大{MAX_OPTIONS}・おすすめは1つ・ほかは自由記述で受ける）: " + " / ".join(opts))
        if hints.get("dropped_options"):
            lines.append("4つを超えたので外す: " + " / ".join(hints["dropped_options"]))
    if hints.get("comment"):
        lines.append(f"--comment に添える1行: {hints['comment']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--subject", required=True, help="これから聞く事項")
    ap.add_argument("--keywords", default=None, help="カンマ区切り。全部の語が当たるほど上に出る")
    ap.add_argument("--employee", default=None, help="聞くボット名（同じボットの判断を少し上げる。絞り込みはしない）")
    ap.add_argument("--options", default=None, help="これから出す選択肢（カンマ区切り）。並べ方の案を返す")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--days", type=int, default=180, help="何日さかのぼるか")
    ap.add_argument("--min-score", type=float, default=0.34, help="似ている度合いの足切り（0〜1）")
    ap.add_argument("--all-surfaces", action="store_true", help="メールの triage なども含めて探す")
    ap.add_argument("--json", action="store_true", help="JSON だけ出す")
    args = ap.parse_args(argv)
    res, code = run(args)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print(res["text"])
        print("---")
        print(json.dumps({k: v for k, v in res.items() if k != "text"}, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
