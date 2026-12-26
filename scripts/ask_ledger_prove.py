#!/usr/bin/env python3
"""質問台帳の実証①〜⑥（アイテム642）。試しの行だけを使い、宛先は手元のファイル（試験先）だけ。

  python3 scripts/ask_ledger_prove.py run      # 記録を ~/.jarvis_state/ask_ledger/proof_<時刻>/ に残す
  python3 scripts/ask_ledger_prove.py run --no-direct   # 直接の口を外す（鍵を作らない）
  python3 scripts/ask_ledger_prove.py purge    # 点検が済んだら試しの行を消す

- AI の代わりに、担当の名前ごとに別のプロセスを動かす（番頭・ジュゲム本人の環境からの呼び出しではない）。
- 直接の口（ask_direct）は、その場で作った試し専用の鍵で呼び、終わりに必ず取り消す。鍵の値は出さない・残さない。
- Slack・メールへ送るコードは入れていない。届いた通数は試験先のファイルの行数で数える。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing as mp
import os
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ask_ledger as al  # noqa: E402
from jarvis_supabase_apply_sql import DEFAULT_REF, _post_query  # noqa: E402

DEST = "test_sink"
Key = Tuple[str, str, str]


class Sink:
    """試験先。1通=1行。台帳とは別に数える。"""

    def __init__(self, path: Path):
        self.path = path

    def post(self, ask_id: int, kind: str, agent: str) -> str:
        ref = f"sink:{secrets.token_hex(4)}"
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ref": ref, "ask_id": ask_id, "kind": kind, "agent": agent, "at": datetime.now(al.JST).isoformat()}) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return ref

    def rows(self, ask_id: Optional[int] = None, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines()] if self.path.exists() else []
        return [r for r in rows if (ask_id is None or r["ask_id"] == ask_id) and (kind is None or r["kind"] == kind)]

    def find(self, ask_id: int, kind: str) -> Optional[str]:
        got = self.rows(ask_id, kind)
        return got[0]["ref"] if got else None


def send(led: al.Ledger, sink: Sink, ask_id: int, agent: str, kind: str) -> Dict[str, Any]:
    return al.send_with_right(led, ask_id, agent, kind, DEST, lambda: sink.post(ask_id, kind, agent), lambda: sink.find(ask_id, kind))


def ledger(token: Optional[str] = None) -> al.Ledger:
    led = al.Ledger.from_env()
    if token is None:
        return led
    return al.Ledger(led.url, os.environ["JARVIS_SUPABASE_PUBLISHABLE_KEY"], token=token)


# ---- 別プロセスで動く「1体の AI」


def child_ask(agent: str, token: Optional[str], key: Key, wording: str, sink_path: str, at: float, q: Any) -> None:
    """聞きたくなった AI: 照会 → 聞いてよければ担当 → 送信権 → 1通。at にそろえて動く。"""
    try:
        led, sink = ledger(token), Sink(Path(sink_path))
        time.sleep(max(0.0, at - time.time()))
        look = led.lookup(key)
        out: Dict[str, Any] = {"agent": agent, "lookup": look.get("action"), "kind": look.get("kind"), "answer": look.get("answer_summary"), "posted": False}
        if look.get("action") == "ask_ok":
            t = led.take(key, agent, summary=wording)
            out.update(taken=t["ok"], ask_id=t.get("ask_id"), kind=t.get("kind"))
            if t["ok"]:
                out["posted"] = send(led, sink, t["ask_id"], agent, "first")["posted"]
        q.put(out)
    except Exception as e:  # 例外も結果として親へ返す（黙って消えない）
        q.put({"agent": agent, "error": f"{type(e).__name__}: {e}"})


def child_crash(ask_id: int, agent: str, sink_path: str, before_post: bool) -> None:
    """送信権を取り、投稿の直前か直後にプロセスごと止まる（結果は書けない）。"""
    if not ledger().send_begin(ask_id, agent, "first", DEST)["ok"]:
        os._exit(1)
    if not before_post:
        Sink(Path(sink_path)).post(ask_id, "first", agent)
    os._exit(9)


def together(jobs: List[Tuple[str, Optional[str], str]], key: Key, sink: Sink, *, same_time: bool = True) -> List[Dict[str, Any]]:
    q: Any = mp.Queue()
    at = time.time() + 3.0
    ps = [mp.Process(target=child_ask, args=(a, tok, key, w, str(sink.path), at + (0 if same_time else i), q)) for i, (a, tok, w) in enumerate(jobs)]
    for p in ps:
        p.start()
    out = [q.get(timeout=60) for _ in ps]
    for p in ps:
        p.join(30)
    return sorted(out, key=lambda r: r["agent"])


def crash(ask_id: int, agent: str, sink: Sink, before_post: bool) -> int:
    p = mp.Process(target=child_crash, args=(ask_id, agent, str(sink.path), before_post))
    p.start()
    p.join(60)
    return p.exitcode if p.exitcode is not None else -1


# ---- 試し専用の鍵


def sql(q: str) -> None:
    status, body, _ = _post_query(os.environ.get("JARVIS_SUPABASE_PROJECT_REF") or DEFAULT_REF, q, os.environ["SUPABASE_ACCESS_TOKEN"])
    if status not in (200, 201):
        raise RuntimeError(f"SQL HTTP {status}: {body[:200]}")


def with_tokens(label: str, fn: Callable[[Dict[str, str]], Any]) -> Any:
    toks = {a: secrets.token_hex(32) for a in ("banto", "jugemu")}
    vals = ",".join(f"('{a}','{label}','{hashlib.sha256(t.encode()).hexdigest()}',true)" for a, t in toks.items())
    try:
        sql(f"insert into ask_private.direct_tokens (agent,label,token_sha256,test_only) values {vals}")
        return fn(toks)
    finally:
        sql(f"update ask_private.direct_tokens set revoked_at = now() where label = '{label}' and revoked_at is null")


# ---- 本体


class Proof:
    def __init__(self, out: Path):
        self.out, self.sink, self.led = out, Sink(out / "sink.jsonl"), ledger()
        self.tag = secrets.token_hex(3)
        self.results: List[Dict[str, Any]] = []

    def key(self, name: str, qtype: str = "zz_go") -> Key:
        target = f"zz_{self.tag}_{name}"
        for kind, code in (("theme", "zz_theme"), ("target", target), ("qtype", "zz_go"), ("qtype", "zz_when")):
            r = self.led.key_add(kind, code, "試し", "taisa")
            assert r["ok"] or r["kind"] == "already_exists", r
        return "zz_theme", target, qtype

    def check(self, no: str, what: str, ok: bool, posts: int, detail: Any) -> None:
        self.results.append({"no": no, "what": what, "ok": bool(ok), "posts": posts, "detail": detail})
        print(f"{'合格' if ok else '不合格'} {no} {what}・試験先に届いた数 {posts}通", flush=True)

    def asked(self, name: str, agent: str = "hawk") -> Tuple[Key, int]:
        k = self.key(name)
        ask_id = self.led.take(k, agent, summary="試しの質問")["ask_id"]
        assert send(self.led, self.sink, ask_id, agent, "first")["ok"]
        return k, ask_id

    def shift(self, ask_id: int, hours: int) -> None:
        assert self.led._call("ask_test_shift", {"p_ask_id": ask_id, "p_hours": hours})["ok"]

    def n(self, ask_id: Optional[int], kind: Optional[str] = None) -> int:
        return len(self.sink.rows(ask_id, kind)) if ask_id else 0

    def p1_p2(self, toks: Dict[str, str]) -> None:
        for route, t in (("代行の口", {}), ("直接の口", toks))[: 2 if toks else 1]:
            k = self.key("answered" + ("_d" if t else ""))
            ask_id = self.led.take(k, "taisa", summary="進めてよいか")["ask_id"]
            assert self.led.answer(ask_id, "taisa", "answered", "進めてよい（試し）", "sink:none")["ok"]
            r = together([("banto", t.get("banto"), "進めてよいですか"), ("jugemu", t.get("jugemu"), "進めてよいですか")], k, self.sink)
            self.check("①", f"回答済み1件・別の2体が聞かずに前の答え（{route}）",
                       all(x.get("lookup") == "use_previous" and x.get("answer") == "進めてよい（試し）" and not x["posted"] for x in r), self.n(ask_id), r)
        k, ask_id = self.asked("wording")
        r = together([("banto", None, "この件、もう始めちゃって大丈夫？"), ("jugemu", None, "着手の可否をご教示ください")], k, self.sink)
        self.check("②", "言い回し違いの同じ質問・2体とも止まる", all(x.get("lookup") == "wait" and not x["posted"] for x in r) and self.n(ask_id) == 1, self.n(ask_id), r)
        r2 = self.led.lookup((k[0], k[1], "zz_when"))
        self.check("②", "問いの型だけ違う似た質問・聞かずに大佐へ", r2.get("kind") == "similar", 0, r2)

    def p3(self, toks: Dict[str, str]) -> None:
        for route, agents, t in (("代行の口", ("hawk", "banto"), {}), ("直接の口", ("banto", "jugemu"), toks))[: 2 if toks else 1]:
            rounds, posts = [], 0
            for i in range(5):
                r = together([(a, t.get(a), "同時の質問") for a in agents], self.key(f"race{i}" + ("_d" if t else "")), self.sink)
                ids = [x["ask_id"] for x in r if x.get("taken")]
                rounds.append(r)
                posts += sum(self.n(i2) for i2 in ids)
            ok = all(sum(bool(x.get("taken")) for x in r) == 1 and not any("error" in x for x in r) and sum(bool(x["posted"]) for x in r) == 1 for r in rounds)
            self.check("③", f"未回答1件を2体が同時に・片方だけ（{route}・5回）", ok and posts == 5, posts, rounds)

    def p4(self) -> None:
        for before, name, want in ((False, "投稿の直後に止める", 1), (True, "投稿の直前に止める", 0)):
            k = self.key("crash_before" if before else "crash_after")
            ask_id = self.led.take(k, "hawk", summary="止まる試し")["ask_id"]
            code = crash(ask_id, "hawk", self.sink, before)
            self.shift(ask_id, 30)
            other = self.led.take(k, "banto", summary="横から")
            again = [send(self.led, self.sink, ask_id, "hawk", "first") for _ in range(2)]
            got = self.n(ask_id)
            ok = code == 9 and not other["ok"] and got == want and not any(x["posted"] for x in again)
            detail: Dict[str, Any] = {"exit": code, "other": other, "again": again}
            if before:
                # 届いていないと確かめて書いた時だけ、1通出し直せる
                ok = ok and again[0]["kind"] == "unconfirmed"
                assert self.led.send_result(again[0]["send_id"], "taisa", "not_sent", note="試験先に質問IDなし")["ok"]
                detail["resend"] = send(self.led, self.sink, ask_id, "hawk", "first")
                got = self.n(ask_id)
                ok = ok and got == 1
                name += "→届いていないと確かめてから出し直す"
            else:
                ok = ok and again[0]["ok"] and again[0].get("status") == "asked"
            self.check("④", name, ok, got, detail)

    def p5(self) -> None:
        k, a = self.asked("follow")
        early = send(self.led, self.sink, a, "hawk", "followup")
        self.shift(a, 33)  # 翌日の朝8時を必ず過ぎる
        other = self.led.take(k, "banto", summary="横から")
        self.check("⑤", "質問済みのまま24時間超・担当が空かない", not other["ok"] and other.get("holder") == "hawk" and early["kind"] == "followup_not_due", self.n(a), {"early": early, "other": other})
        r = [send(self.led, self.sink, a, "hawk", "followup") for _ in range(3)]
        self.shift(a, 48)
        r.append(send(self.led, self.sink, a, "hawk", "followup"))
        self.check("⑤", "翌日のフォローは1通だけ（4回試す）", self.n(a, "followup") == 1, self.n(a, "followup"), r)
        for outcome in ("answered", "not_needed", "on_hold"):
            _, b = self.asked(f"f_{outcome}")
            self.shift(b, 33)
            hold = datetime.fromtimestamp(time.time() + 86400, al.JST).isoformat() if outcome == "on_hold" else None
            assert self.led.answer(b, "jugemu", outcome, "試し", "sink:none", hold_until=hold)["ok"]
            f = send(self.led, self.sink, b, "hawk", "followup")
            self.check("⑤", f"{outcome} の後のフォロー", not f["ok"] and self.n(b, "followup") == 0, self.n(b, "followup"), f)
        _, c = self.asked("handover")
        self.shift(c, 33)
        assert self.led.handover(c, "banto", "taisa", "試し: 担当が止まった")["ok"]
        old = send(self.led, self.sink, c, "hawk", "followup")
        n_old = self.n(c, "followup")
        self.check("⑤", "交代後の旧担当のフォロー", old.get("kind") == "not_holder" and n_old == 0, n_old, old)
        new = send(self.led, self.sink, c, "banto", "followup")
        self.check("⑤", "交代後の新担当は聞き直さず続きから", self.n(c, "first") == 1 and self.n(c, "followup") == 1, self.n(c), new)

    def p6(self, toks: Dict[str, str]) -> None:
        k = "/".join(self.key("intake"))
        me = "miss_lemon"

        def line(ref: str, text: str, sender: str = me) -> Tuple[Dict[str, Any], str]:
            ref = f"{ref}:{self.tag}"  # 前の回の受付と同じ参照にしない
            r = al.intake(self.led, sender, ref, text)
            return r, al.intake_reply(sender, ref, r)

        reg = f"質問台帳 登録 鍵={k} 要旨=試しの登録"
        r1, t1 = line("test:1", reg)
        r1b, _ = line("test:1", reg)
        after_reg = self.n(r1["ask_id"])
        r2, t2 = line("test:2", f"質問台帳 送信権 質問ID={r1['ask_id']} 種類=初回 送り先={DEST}")
        place = self.sink.post(r1["ask_id"], "first", me) if r2["ok"] else ""
        r3, t3 = line("test:3", f"質問台帳 送信結果 送信ID={r2['send_id']} 結果=届いた 場所={place}")
        r4, t4 = line("test:4", f"質問台帳 照会 鍵={k}", "captain_300")
        r5, t5 = line("test:5", f"質問台帳 回答 質問ID={r1['ask_id']} 結果=回答済み 要旨=了承（試し） 参照={place}")
        r6, t6 = line("test:6", f"質問台帳 照会 鍵={k}", "captain_300")
        ok = (r1["ok"] and r1b["ask_id"] == r1["ask_id"] and after_reg == 0 and r2["ok"] and r3["ok"] and r4["action"] == "wait" and r5["ok"] and r6["action"] == "use_previous")
        self.check("⑥", "受付経由の登録→送信権→結果→回答と、返す1行", ok and self.n(r1["ask_id"]) == 1, self.n(r1["ask_id"]), [t1, t2, t3, t4, t5, t6])
        for a in toks:
            led = ledger(toks[a])
            dk = self.key(f"direct_{a}")
            t = led.take(dk, "hawk", summary="直接の登録")  # 名乗っても鍵の持ち主になる
            s = send(led, self.sink, t["ask_id"], a, "first")
            ans = led.answer(t["ask_id"], a, "answered", "了承（試し）", "sink:none", valid_until=datetime.fromtimestamp(time.time() + 86400, al.JST).isoformat())
            ok = t.get("holder") == a and s["ok"] and ans["ok"] and led.lookup(dk)["action"] == "use_previous"
            self.check("⑥", f"{al.who(a)}の鍵で直接の登録→送信→回答→照会", ok and self.n(t["ask_id"]) == 1, self.n(t["ask_id"]), [t, s, ans])

    def finish(self) -> int:
        sends = self.led._http("GET", "ask_ledger_sends?select=ask_id,kind,dest,status&order=id")
        ids = {r["ask_id"] for r in self.sink.rows()}
        mine = [s for s in sends if s["ask_id"] in ids]
        twice = [k for k in {(r["ask_id"], r["kind"]) for r in self.sink.rows()} if len(self.sink.rows(*k)) > 1]
        self.check("計", "試験先の行と台帳の「届いた」が同じ・二重なし・試験先以外の送り先なし",
                   sum(s["status"] == "sent" for s in mine) == len(self.sink.rows()) and not twice and all(s["dest"] == DEST for s in sends), len(self.sink.rows()), {"twice": twice})
        self.results.sort(key=lambda r: "①②③④⑤⑥計".index(r["no"]))
        bad = [r for r in self.results if not r["ok"]]
        (self.out / "result.json").write_text(json.dumps(self.results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"記録: {self.out}\n合格 {len(self.results) - len(bad)}／{len(self.results)}・松野さんへの送信のコードなし")
        return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="質問台帳の実証（試しの行だけ）")
    ap.add_argument("cmd", choices=["run", "purge"])
    ap.add_argument("--no-direct", action="store_true", help="直接の口を外す（試しの鍵も作らない）")
    a = ap.parse_args()
    if a.cmd == "purge":
        print(ledger()._call("ask_purge_test", {}))
        return 0
    stamp = datetime.now(al.JST).strftime("%Y%m%d_%H%M%S")
    out = Path.home() / ".jarvis_state" / "ask_ledger" / f"proof_{stamp}"
    out.mkdir(mode=0o700, parents=True)
    p = Proof(out)

    def body(toks: Dict[str, str]) -> None:
        # 組ごとに鍵（質問）が別なので、並べて動かす
        with ThreadPoolExecutor(max_workers=5) as ex:
            for f in [ex.submit(p.p1_p2, toks), ex.submit(p.p3, toks), ex.submit(p.p4), ex.submit(p.p5), ex.submit(p.p6, toks)]:
                f.result()

    if a.no_direct:
        body({})
    else:
        with_tokens(f"proof_{stamp}", body)
    return p.finish()


if __name__ == "__main__":
    raise SystemExit(main())
