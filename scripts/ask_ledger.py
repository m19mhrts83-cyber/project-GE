#!/usr/bin/env python3
"""質問の予約・照会台帳の CLI（アイテム642・試し用）。

松野さんに聞く前に鍵（テーマ/対象/問いの型）で引き、「聞いてよい／待つ／前の答えを使う」を返す。
使い方の正本: docs/AIエージェントチーム/80_質問の予約照会台帳_20261226.md
表と専用関数: apps/jarvis-dashboard/supabase/migrations/20261227_ask_ledger*.sql

  python3 scripts/ask_ledger.py keys
  python3 scripts/ask_ledger.py check ai_ops/general/policy --as taisa --run-kind patrol --candidate p1228-1
  python3 scripts/ask_ledger.py take ai_ops/general/policy --as taisa --summary '要旨'
  python3 scripts/ask_ledger.py send-begin 12 --as taisa --kind first --dest slack_dm
  python3 scripts/ask_ledger.py send-result 34 --as taisa --result sent --place slack:...
  python3 scripts/ask_ledger.py answer 12 --as banto --outcome answered --summary '了承' --ref slack:...
  python3 scripts/ask_ledger.py dup-mark 12 --as banto                       # 松野さんが「重複」と言った（自分が送った質問）
  python3 scripts/ask_ledger.py dup-mark --request-id chat-20261228-1 --as banto  # 質問ID なし＝台帳にない重複
  python3 scripts/ask_ledger.py open
  python3 scripts/ask_ledger.py intake --from miss_lemon --ref slack:... --line '質問台帳 登録 鍵=... 要旨=...'
  python3 scripts/ask_ledger.py key-add target deal_012 '呼び名' --as taisa

終了コード: 0＝聞いてよい・書けた／10＝待つ／11＝前の答えを使う／3＝断られた／2＝台帳が読めない・書けない（聞かずに止める）
既定は試しの行だけ。本番の行は --live（大佐が運用に入れてから）。
接続: 大佐側は .env.jarvis_private の service_role。番頭・ジュゲム・ミス・レモンは --direct（ASK_LEDGER_TOKEN と publishable key。担当は鍵で決まる）。
Slack への投稿・読み取りはしない。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from watch_ask_lib import load_private_env  # noqa: E402

JST = timezone(timedelta(hours=9))
AGENT_RE = re.compile(r"^(taisa|banto|hawk|jugemu|miss_lemon|captain_[0-9]{3}|specialist_00[1-6])$")
AGENT_LABEL = {"taisa": "大佐", "banto": "番頭", "hawk": "ホーク", "jugemu": "ジュゲム", "miss_lemon": "ミス・レモン",
               "specialist_001": "ジョナサン", "specialist_002": "ジョセフ", "specialist_003": "ディオ",
               "specialist_004": "ワムウ", "specialist_005": "ブチャラティ", "specialist_006": "スピードワゴン"}
RUN_KINDS = ("morning_brief", "patrol", "scheduled", "adhoc", "unknown")  # 朝のまとめ・見回り・ほかの定時・その都度・不明
CANDIDATE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,59}$")
ACTIONS = ("ask_ok", "wait", "use_previous")
EXIT = {"ask_ok": 0, "wait": 10, "use_previous": 11}
EXIT_REFUSED = 3
EXIT_UNREADABLE = 2
STATUS_LABEL = {
    "claimed": "担当確保",
    "sending": "送信権確保（送信中か結果不明）",
    "asked": "質問済み",
    "waiting": "回答待ち（フォロー済み）",
    "on_hold": "保留",
    "similar": "似た質問あり（大佐が同じかを決める）",
}
CLOSED_LABEL = {"answered": "回答済み", "not_needed": "不要", "released": "返却済み", "expired": "担当の期限切れ", "hold_over": "保留の期限切れ"}
UNREADABLE = "台帳が読めない・書けない。前例なしではない。聞かずに止めて大佐へ"


class LedgerError(RuntimeError):
    """台帳が読めない・書けない・返事の形がおかしい。「前例なし」と扱わない。"""


class Ledger:
    """専用関数だけを呼ぶ。direct=True は鍵で担当が決まる口（ask_direct）。"""

    def __init__(self, url: str, key: str, *, token: Optional[str] = None, is_test: bool = True, opener: Optional[Callable[..., Any]] = None):
        self.url, self.key, self.token, self.is_test = url.rstrip("/"), key, token, is_test
        self.opener = opener or urllib.request.urlopen

    @classmethod
    def from_env(cls, *, direct: bool = False, is_test: bool = True) -> "Ledger":
        load_private_env()
        url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
        name = "JARVIS_SUPABASE_PUBLISHABLE_KEY" if direct else "JARVIS_SUPABASE_SERVICE_ROLE_KEY"
        key = (os.environ.get(name) or "").strip()
        token = (os.environ.get("ASK_LEDGER_TOKEN") or "").strip() if direct else None
        if not url or not key or (direct and not token):
            raise LedgerError("接続の設定が無い（JARVIS_SUPABASE_URL・%s%s）" % (name, "・ASK_LEDGER_TOKEN" if direct else ""))
        return cls(url, key, token=token, is_test=is_test)

    def _http(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
        headers = {"apikey": self.key, "Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            headers["x-ask-token"] = self.token
        else:
            headers["Authorization"] = f"Bearer {self.key}"
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.url}/rest/v1/{path}", data=data, headers=headers, method=method)
        try:
            with self.opener(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise LedgerError(f"HTTP {e.code}") from None
        except (OSError, ValueError) as e:  # URLError・時間切れ・JSON でない
            raise LedgerError(type(e).__name__) from None

    def _call(self, fn: str, args: Dict[str, Any], op: Optional[str] = None) -> Dict[str, Any]:
        """op があり direct なら ask_direct へ。p_ は外し、担当・試しの別は鍵に任せる。"""
        if self.token:
            if not op:
                raise LedgerError(f"直接の口ではできない操作: {fn}")
            p = {k[2:]: v for k, v in args.items() if v is not None and k not in ("p_agent", "p_is_test", "p_source", "p_cleared_by", "p_clear_note")}
            p["expect_test"] = self.is_test
            res = self._http("POST", "rpc/ask_direct", {"p_op": op, "p": p})
        else:
            res = self._http("POST", f"rpc/{fn}", {k: v for k, v in args.items() if v is not None})
        if not isinstance(res, dict) or not isinstance(res.get("ok"), bool):
            raise LedgerError("返事の形が違う")
        if res.get("kind") == "not_authorized":
            raise LedgerError("鍵が通らない")
        # 鍵が試し専用なのに本番のつもり（またはその逆）で読み書きしない
        if self.token and (res.get("kind") == "mode_mismatch" or res.get("is_test") is not self.is_test):
            raise LedgerError("鍵の試し/本番が指定と違う")
        return res

    def lookup(self, key: Tuple[str, str, str], agent: Optional[str] = None, *, run_kind: Optional[str] = None, candidate: Optional[str] = None,
               after_send: bool = False) -> Dict[str, Any]:
        """照会。誰が・どの実行で・どの候補を引いたかだけが残る（質問の文と鍵は残らない）。"""
        if candidate is not None and not CANDIDATE_RE.match(candidate):
            raise ValueError("候補の ID は英数字と _ . : - だけで60字まで（言葉や名前は書かない）")
        r = self._call("ask_lookup_logged", dict(p_theme=key[0], p_target=key[1], p_qtype=key[2], p_agent=agent, p_run_kind=run_kind,
                                                 p_candidate_id=candidate, p_after_send=True if after_send else None, p_is_test=self.is_test), "lookup")
        if r["ok"] and r.get("action") not in ACTIONS:
            raise LedgerError("返事の形が違う")
        return r

    def take(self, key: Tuple[str, str, str], agent: str, *, summary: Optional[str] = None, due: Optional[str] = None, request_id: Optional[str] = None,
             cleared_note: Optional[str] = None, source: str = "cli") -> Dict[str, Any]:
        if cleared_note and agent != "taisa":
            raise ValueError("別の質問と決めるのは大佐だけ（--as taisa）")
        return self._call("ask_take", dict(
            p_theme=key[0], p_target=key[1], p_qtype=key[2], p_agent=agent, p_summary=summary, p_answer_due_at=due, p_request_id=request_id,
            p_cleared_by="taisa" if cleared_note else None, p_clear_note=cleared_note, p_source=source, p_is_test=self.is_test), "take")

    def release(self, ask_id: int, agent: str) -> Dict[str, Any]:
        return self._call("ask_release", dict(p_ask_id=ask_id, p_agent=agent), "release")

    def send_begin(self, ask_id: int, agent: str, kind: str, dest: str) -> Dict[str, Any]:
        return self._call("ask_send_begin", dict(p_ask_id=ask_id, p_agent=agent, p_kind=kind, p_dest=dest), "send_begin")

    def send_result(self, send_id: int, agent: str, result: str, place: Optional[str] = None, note: Optional[str] = None) -> Dict[str, Any]:
        return self._call("ask_send_result", dict(p_send_id=send_id, p_agent=agent, p_result=result, p_place_ref=place, p_note=note), "send_result")

    def answer(self, ask_id: int, agent: str, outcome: str, summary: str, ref: str, *, condition: Optional[str] = None, answered_at: Optional[str] = None,
               decision_id: Optional[int] = None, valid_until: Optional[str] = None, hold_until: Optional[str] = None) -> Dict[str, Any]:
        return self._call("ask_answer", dict(
            p_ask_id=ask_id, p_agent=agent, p_outcome=outcome, p_summary=summary, p_ref=ref, p_condition=condition, p_answered_at=answered_at,
            p_owner_decision_id=decision_id, p_valid_until=valid_until, p_hold_until=hold_until), "answer")

    def dup_mark(self, agent: Optional[str], ask_id: Optional[int] = None, *, place: str = "direct_chat", said_at: Optional[str] = None,
                 request_id: Optional[str] = None) -> Dict[str, Any]:
        """松野さんが「重複」と言った印。質問ID は自分が送った物だけ。無い時は「台帳にない重複」で、request_id が要る。"""
        if ask_id is None and not request_id:
            raise ValueError("質問ID が無い時は --request-id が要る（同じ番号は何度書いても1件）")
        return self._call("ask_dup_mark", dict(p_agent=agent, p_ask_id=ask_id, p_place=place, p_said_at=said_at, p_request_id=request_id,
                                               p_is_test=self.is_test), "dup_mark")

    def handover(self, ask_id: int, to: str, by: str, reason: str) -> Dict[str, Any]:
        return self._call("ask_handover", dict(p_ask_id=ask_id, p_to_agent=to, p_by=by, p_reason=reason))

    def key_add(self, kind: str, code: str, label: str, by: Optional[str]) -> Dict[str, Any]:
        if by != "taisa":
            raise ValueError("一覧に足すのは大佐だけ（--as taisa）")
        return self._call("ask_key_add", dict(p_kind=kind, p_code=code, p_label=label, p_by=by, p_is_test=self.is_test))

    def _rows(self, table: str, query: str, op: str) -> List[Dict[str, Any]]:
        rows = self._call("", {}, op).get("items") if self.token else self._http("GET", f"{table}?{query}")
        if not isinstance(rows, list):
            raise LedgerError("返事の形が違う")
        return rows

    def keys(self) -> List[Dict[str, Any]]:
        return self._rows("ask_ledger_keys", "select=kind,code,label&active=is.true&order=kind,code" + ("" if self.is_test else "&is_test=is.false"), "keys")

    def open_rows(self) -> List[Dict[str, Any]]:
        return self._rows("ask_ledger", "select=id,theme,target,qtype,status,holder,question_summary,asked_at,answer_due_at,last_followup_at,next_followup_at,hold_until"
                          f"&is_test=is.{str(self.is_test).lower()}&status=in.(claimed,sending,asked,waiting,on_hold)&order=id", "open")

    def lookups(self, limit: int = 30) -> List[Dict[str, Any]]:
        """照会の記録（大佐側だけ）。"""
        if self.token:
            raise LedgerError("直接の口ではできない操作: lookups")
        return self._rows("ask_ledger_lookups", f"select=at,agent,run_kind,candidate_id,action,after_send&is_test=is.{str(self.is_test).lower()}&order=id.desc&limit={limit}", "")


def send_with_right(led: Ledger, ask_id: int, agent: str, kind: str, dest: str,
                    post: Callable[[], str], find: Callable[[], Optional[str]]) -> Dict[str, Any]:
    """送る時の決まった順: 送る前に記録 → 1通送る → 結果を記録。

    前の送信が送信中・結果不明なら送らない。送り先に同じ質問IDがあるか（find）だけ見て、あれば「届いた」と記録する。
    無い時も自動では送り直さない（unconfirmed を返す。大佐が確かめて not_sent を書いてから取り直す）。
    """
    b = led.send_begin(ask_id, agent, kind, dest)
    if not b["ok"]:
        if b.get("kind") != "send_open" or b.get("send_kind") != kind:
            return dict(b, posted=False)
        place = find()
        if not place:
            return dict(b, kind="unconfirmed", posted=False)
        return dict(led.send_result(b["send_id"], agent, "sent", place), posted=False)
    try:
        place = post()
    except Exception as e:  # 送れたか分からない → 結果不明で押さえたまま
        led.send_result(b["send_id"], agent, "unknown", note=type(e).__name__)
        return dict(b, ok=False, kind="unknown", posted=None)
    return dict(led.send_result(b["send_id"], agent, "sent", place), posted=True)


# ---------------------------------------------------------------- 表示


def jst(v: Optional[str]) -> str:
    if not v:
        return "—"
    s = re.sub(r"\.(\d{1,6})\d*", lambda m: "." + m.group(1).ljust(6, "0"), v.replace("Z", "+00:00"))
    return datetime.fromisoformat(s).astimezone(JST).strftime("%-m/%-d %H:%M")


def who(agent: Optional[str]) -> str:
    return AGENT_LABEL.get(agent or "", agent or "—")


def describe(r: Dict[str, Any]) -> str:
    """照会・担当確保の返事を1行にする。"""
    kind = r.get("kind")
    if kind == "unknown_key":
        return f"待つ: 一覧に無い鍵（{r.get('fields')}）。聞かずに大佐へ。大佐が一覧に足す"
    action = r.get("action")
    if action == "ask_ok":
        return "聞いてよい: 前の質問・有効な答えはない。先に担当を取ること" + {"answer_expired": "（前の答えは期限切れ）", "hold_over": "（保留の期限が過ぎた）"}.get(str(kind), "")
    if action == "use_previous":
        cond = f"・条件 {r['answer_condition']}" if r.get("answer_condition") else ""
        head = "不要とのこと" if kind == "not_needed" else "前の答え"
        return (f"前の答えを使う: 質問ID {r.get('ask_id')}・{head}「{r.get('answer_summary')}」{cond}・{jst(r.get('answered_at'))}"
                f"・参照 {r.get('answer_ref')}・有効期限 {jst(r.get('valid_until')) if r.get('valid_until') else 'なし'}"
                f"・書いた者 {who(r.get('answer_recorded_by'))}")
    if action == "wait" and kind == "similar":
        ids = "・".join(f"{x['ask_id']}（{x['qtype']}）" for x in r.get("similar") or [])
        return f"待つ: {STATUS_LABEL['similar']}・質問ID {ids}"
    if action == "wait":
        extra = f"・保留は {jst(r.get('hold_until'))} まで" if kind == "on_hold" else f"・次のフォロー {jst(r.get('next_followup_at'))}"
        if r.get("send_state") in ("sending", "unknown"):
            extra += "・届いたか未確認（確かめるまで空かない）"
        return f"待つ: 質問ID {r.get('ask_id', '—')}・{STATUS_LABEL.get(str(kind), kind)}・担当 {who(r.get('holder'))}{extra}"
    if kind == "request_closed":
        return f"断られた: この依頼はもう終わっている（質問ID {r.get('ask_id')}・{CLOSED_LABEL.get(str(r.get('status')), r.get('status'))}）。聞かずに照会からやり直す"
    if r.get("ok") and kind in ("dup_marked", "already_marked"):
        where = f"質問ID {r['ask_id']}" if r.get("ask_id") else "台帳にない重複"
        return f"重複の印を{'書いた' if kind == 'dup_marked' else 'もう書いてある'}: {where}"
    if r.get("ok"):
        ids = "・".join(f"{label} {r[k]}" for k, label in (("ask_id", "質問ID"), ("send_id", "送信ID")) if r.get(k))
        return f"できた: {kind}" + (f"・{ids}" if ids else "")
    return f"断られた: {kind}" + (f"（{r['fields']}）" if r.get("fields") else "")


def exit_code(r: Dict[str, Any]) -> int:
    if r.get("kind") == "unknown_key":
        return EXIT["wait"]
    if r.get("action") in EXIT:
        return EXIT[r["action"]]
    return 0 if r.get("ok") else EXIT_REFUSED


# ---------------------------------------------------------------- 受付（直接書けない AI の1行を大佐側が写す）

LINE_RE = re.compile(r"^質問台帳\s+(照会|登録|返却|送信権|送信結果|回答)(?:\s+(.*))?$")
LINE_KEYS = {
    "照会": ({"鍵"}, set()),
    "登録": ({"鍵", "要旨"}, {"回答期限"}),
    "返却": ({"質問ID"}, set()),
    "送信権": ({"質問ID", "種類", "送り先"}, set()),
    "送信結果": ({"送信ID", "結果"}, {"場所", "根拠"}),
    "回答": ({"質問ID", "結果", "要旨", "参照"}, {"条件", "有効期限", "保留期限", "判断ID"}),
}
ALL_LINE_KEYS = sorted({k for need, opt in LINE_KEYS.values() for k in need | opt}, key=len, reverse=True)
FIELD_RE = re.compile(r"(?:^|\s)(%s)=" % "|".join(ALL_LINE_KEYS))
KIND_JA = {"初回": "first", "フォロー": "followup"}
SENT_JA = {"届いた": "sent", "届いていない": "not_sent", "不明": "unknown"}
OUTCOME_JA = {"回答済み": "answered", "不要": "not_needed", "保留": "on_hold"}


def parse_line(line: str) -> Tuple[str, Dict[str, str]]:
    """「質問台帳 登録 鍵=a/b/c 要旨=…」を読む。分からない物は推測せず ValueError。"""
    text = line.strip()
    if "\n" in text:
        raise ValueError("1行だけにする")
    m = LINE_RE.match(text)
    if not m:
        raise ValueError("形は「質問台帳 照会|登録|返却|送信権|送信結果|回答 項目=値 …」")
    op, rest = m.group(1), m.group(2) or ""
    marks = list(FIELD_RE.finditer(rest))
    if rest[: marks[0].start() if marks else len(rest)].strip():
        raise ValueError("項目=値 の形でない言葉がある")
    f: Dict[str, str] = {}
    for i, x in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(rest)
        if x.group(1) in f:
            raise ValueError(f"{x.group(1)} が2つある")
        f[x.group(1)] = rest[x.end():end].strip()
    need, opt = LINE_KEYS[op]
    missing, extra = need - {k for k, v in f.items() if v}, set(f) - need - opt
    if missing or extra:
        raise ValueError("・".join([f"{k} が要る" for k in sorted(missing)] + [f"{k} は使えない" for k in sorted(extra)]))
    return op, f


def parse_key(text: str) -> Tuple[str, str, str]:
    parts = text.split("/")
    if len(parts) != 3 or not all(re.match(r"^[a-z0-9][a-z0-9_-]{0,59}$", p) for p in parts):
        raise ValueError("鍵は テーマ/対象/問いの型（一覧の英字の値）")
    return parts[0], parts[1], parts[2]


def parse_when(text: Optional[str]) -> Optional[str]:
    """2026-12-28 か 2026-12-28T18:00（日本時間）。日付だけならその日の終わり。"""
    if not text:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        text += "T23:59"
    d = datetime.fromisoformat(text)
    return (d if d.tzinfo else d.replace(tzinfo=JST)).isoformat()


def pick(table: Dict[str, str], value: str, name: str) -> str:
    if value not in table:
        raise ValueError(f"{name} は {'・'.join(table)} のどれか")
    return table[value]


def intake(led: Ledger, sender: str, ref: str, line: str) -> Dict[str, Any]:
    """受付の1行を正本へ写す。sender は大佐側が投稿者から確かめた AI（本文では名乗らせない）。ref は受付の投稿の参照。"""
    op, f = parse_line(line)
    if op == "照会":
        return led.lookup(parse_key(f["鍵"]), sender, candidate=ref if CANDIDATE_RE.match(ref) else None)
    if op == "登録":
        return led.take(parse_key(f["鍵"]), sender, summary=f["要旨"], due=parse_when(f.get("回答期限")), request_id=ref, source="intake")
    if op == "返却":
        return led.release(int(f["質問ID"]), sender)
    if op == "送信権":
        return led.send_begin(int(f["質問ID"]), sender, pick(KIND_JA, f["種類"], "種類"), f["送り先"])
    if op == "送信結果":
        return led.send_result(int(f["送信ID"]), sender, pick(SENT_JA, f["結果"], "結果"), f.get("場所"), f.get("根拠"))
    return led.answer(int(f["質問ID"]), sender, pick(OUTCOME_JA, f["結果"], "結果"), f["要旨"], f["参照"], condition=f.get("条件"),
                      decision_id=int(f["判断ID"]) if f.get("判断ID") else None,
                      valid_until=parse_when(f.get("有効期限")), hold_until=parse_when(f.get("保留期限")))


def intake_reply(sender: str, ref: str, r: Dict[str, Any]) -> str:
    """受付のスレッドへ返す1行。聞いてよいのは「送信権」が取れた時だけと毎回分かるようにする。"""
    text = describe(r)
    if r.get("ok") and r.get("kind") in ("taken", "duplicate_request"):
        text = f"担当を取れた: 質問ID {r['ask_id']}（期限 {jst(r.get('expires_at'))}）。まだ聞かない。次に送信権を頼む"
    elif r.get("ok") and r.get("kind") == "send_right":
        text = f"送信権を取れた: 送信ID {r['send_id']}・質問ID {r['ask_id']}。1通だけ送り、文に質問IDを入れて、送信結果を知らせる"
    elif r.get("action") == "ask_ok":
        text += "。登録するまで聞かない"
    return f"質問台帳 結果 宛={who(sender)} 受付={ref} {text}"


# ---------------------------------------------------------------- CLI


def agent_arg(v: str) -> str:
    if not AGENT_RE.match(v):
        raise argparse.ArgumentTypeError("taisa・banto・hawk・jugemu・miss_lemon・captain_NNN・specialist_001〜006 のどれか")
    return v


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="質問の予約・照会台帳（試し用）")
    ap.add_argument("--live", action="store_true", help="本番の行を使う（大佐が運用に入れてから）")
    ap.add_argument("--direct", action="store_true", help="自分の鍵（ASK_LEDGER_TOKEN）で呼ぶ。担当は鍵で決まる")
    ap.add_argument("--json", action="store_true", help="返事をそのまま JSON で出す")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keys", help="鍵の一覧")
    sub.add_parser("open", help="未完了の質問")
    sub.add_parser("lookups", help="照会の記録を新しい順に30件（大佐側だけ。試しが残ったかを見る）")
    p = sub.add_parser("check", help="聞く前の照会（引いた記録が本文なしで残る）")
    p.add_argument("key")
    p.add_argument("--run-kind", choices=RUN_KINDS, help="実行の種類。分からなければ付けない（unknown）")
    p.add_argument("--candidate", help="候補の短い ID（言葉は書かない）。take の --request-id にも同じ値を使う")
    p.add_argument("--after-send", action="store_true", help="急ぎで先に聞き、後から登録する時だけ")
    p = sub.add_parser("take", help="担当を取る")
    p.add_argument("key")
    p.add_argument("--summary", required=True)
    p.add_argument("--due", help="回答期限 2026-12-28 か 2026-12-28T18:00")
    p.add_argument("--request-id")
    p.add_argument("--cleared-note", help="大佐だけ: 似た質問・前の答えがあっても別の質問と決めた理由")
    p = sub.add_parser("release", help="送らずに返す")
    p.add_argument("ask_id", type=int)
    p = sub.add_parser("send-begin", help="送信権を取る（送る前）")
    p.add_argument("ask_id", type=int)
    p.add_argument("--kind", choices=["first", "followup"], required=True)
    p.add_argument("--dest", required=True, help="送り先の種類（試しは test_sink だけ）")
    p = sub.add_parser("send-result", help="送った結果を書く")
    p.add_argument("send_id", type=int)
    p.add_argument("--result", choices=["sent", "not_sent", "unknown"], required=True)
    p.add_argument("--place")
    p.add_argument("--note")
    p = sub.add_parser("answer", help="回答・不要・保留を書く")
    p.add_argument("ask_id", type=int)
    p.add_argument("--outcome", choices=["answered", "not_needed", "on_hold"], required=True)
    p.add_argument("--summary", required=True)
    p.add_argument("--ref", required=True)
    p.add_argument("--condition")
    p.add_argument("--decision-id", type=int, help="owner_decisions の id")
    p.add_argument("--valid-until")
    p.add_argument("--hold-until")
    p = sub.add_parser("dup-mark", help="松野さんが「重複」と言った印を書く（言葉や質問の文は書かない）")
    p.add_argument("ask_id", type=int, nargs="?", help="自分が送った質問の質問ID。無ければ「台帳にない重複」")
    p.add_argument("--place", choices=["direct_chat", "slack_dm"], default="direct_chat", help="言われた場所（公開チャンネルの 🔁 は集計が拾うので書かない）")
    p.add_argument("--said-at", help="言われた時刻 2026-12-28T18:00（既定は今）")
    p.add_argument("--request-id", help="質問ID が無い時に必須。同じ番号は何度書いても1件")
    p = sub.add_parser("handover", help="付け替え（大佐、予備は番頭）")
    p.add_argument("ask_id", type=int)
    p.add_argument("--to", type=agent_arg, required=True)
    p.add_argument("--reason", required=True)
    p = sub.add_parser("key-add", help="大佐だけ: 一覧に足す（公開しない名前は番号などの言い換えで）")
    p.add_argument("kind", choices=["theme", "target", "qtype"])
    p.add_argument("code")
    p.add_argument("label")
    p = sub.add_parser("intake", help="受付の1行を正本へ写し、返す1行を出す（投稿はしない）")
    p.add_argument("--from", dest="sender", type=agent_arg, required=True, help="投稿者から確かめた AI")
    p.add_argument("--ref", required=True, help="受付の投稿の参照（同じ参照は2回処理しても1行）")
    p.add_argument("--line", required=True)
    for name in ("check", "take", "release", "send-begin", "send-result", "answer", "dup-mark", "handover", "key-add"):
        sub.choices[name].add_argument("--as", dest="agent", type=agent_arg, help="どの AI として（--direct では不要）")
    return ap


def run(a: argparse.Namespace, led: Ledger) -> Tuple[Any, str, int]:
    if a.cmd == "keys":
        rows = led.keys()
        return rows, "\n".join(f"{x['kind']:<7}{x['code']:<16}{x['label']}" for x in rows), 0
    if a.cmd == "open":
        rows = led.open_rows()
        text = "\n".join(f"{x.get('ask_id') or x.get('id')} {x['theme']}/{x['target']}/{x['qtype']} {STATUS_LABEL[x['status']]}・担当 {who(x['holder'])}"
                         f"・回答期限 {jst(x.get('answer_due_at'))}・次のフォロー {jst(x.get('next_followup_at'))}" for x in rows)
        return rows, text or "未完了の質問は0件（台帳は読めた）", 0
    if a.cmd == "lookups":
        rows = led.lookups()
        text = "\n".join(f"{jst(x['at'])} {who(x['agent'])} {x['run_kind']} 候補 {x['candidate_id'] or '—'} → {x['action']}" + ("・事後登録" if x["after_send"] else "") for x in rows)
        return rows, text or "照会の記録は0件（読めた）", 0
    if a.cmd == "intake":
        r = intake(led, a.sender, a.ref, a.line)
        return r, intake_reply(a.sender, a.ref, r), exit_code(r)
    if a.cmd == "check":
        r = led.lookup(parse_key(a.key), a.agent, run_kind=a.run_kind, candidate=a.candidate, after_send=a.after_send)
    elif a.cmd == "key-add":
        r = led.key_add(a.kind, a.code, a.label, a.agent)
    else:
        if not a.agent and not a.direct:
            raise ValueError("--as が要る")
        if a.cmd == "take":
            r = led.take(parse_key(a.key), a.agent, summary=a.summary, due=parse_when(a.due), request_id=a.request_id, cleared_note=a.cleared_note)
        elif a.cmd == "release":
            r = led.release(a.ask_id, a.agent)
        elif a.cmd == "send-begin":
            r = led.send_begin(a.ask_id, a.agent, a.kind, a.dest)
        elif a.cmd == "send-result":
            r = led.send_result(a.send_id, a.agent, a.result, a.place, a.note)
        elif a.cmd == "answer":
            r = led.answer(a.ask_id, a.agent, a.outcome, a.summary, a.ref, condition=a.condition, decision_id=a.decision_id,
                           valid_until=parse_when(a.valid_until), hold_until=parse_when(a.hold_until))
        elif a.cmd == "dup-mark":
            r = led.dup_mark(a.agent, a.ask_id, place=a.place, said_at=parse_when(a.said_at), request_id=a.request_id)
        else:
            r = led.handover(a.ask_id, a.to, a.agent, a.reason)
    return r, describe(r), exit_code(r)


def main(argv: Optional[List[str]] = None, led: Optional[Ledger] = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        led = led or Ledger.from_env(direct=a.direct, is_test=not a.live)
        res, text, code = run(a, led)
    except LedgerError as e:
        print(f"{UNREADABLE}（{e}）", file=sys.stderr)
        return EXIT_UNREADABLE
    except ValueError as e:
        print(f"書き方が違う: {e}", file=sys.stderr)
        return EXIT_REFUSED
    print(json.dumps(res, ensure_ascii=False) if a.json else text)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
