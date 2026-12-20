#!/usr/bin/env python3
"""判断の問いを「Orca のアイテム」と「Slack の DM」で揃える（2026-12-20・アイテム567）。

松野さんは同じ問いに、アイテム（Needs you の --ask/--option）からも Slack の DM（まとめ「A1 B2」・個別の問い）からも
答えられる。片方で答えたら、もう片方は自動で済みにする。

  Slack → アイテム（watch_ask_inbox.py が受け持つ。各ボットの 5 分おきの「判断ボタンの受け取り」）:
    答えは watch_ask_picks に入り、そのボットの回がアイテムへ「Slack で答え: …」とコメントし、
    done で Needs you から In progress に移す（done はボットのチャットで打たれるので item set が通る）。
  アイテム → Slack（この部品・大佐の 5 分おきの回）:
    precheck  AI なし。開いている問いのアイテムを `orca bot item show` で読み、
              アイテムで答え済み・閉じた・Needs you でなくなった問いを探す。
              まだ送っていない（まとめ待ちの）物はその場で待ち行列から外す（Slack に触れない）。
              DM の編集が要る物があれば exit 0（大佐の回を起こす）、無ければ exit 1。
    apply     大佐の回で打つ。送ってある DM（まとめの行・個別の DM）に「✅アイテムで回答済み」を編集で付ける。
              新しい投稿はしない。
  送る前の点検: watch_ask_digest.py send が、まとめを送る直前に settle（待ち行列の分）を通す。
  両方で答えが来た時: 先に入った答えを正とする。後の答えが違う時だけ 1 行で知らせる（上書きしない）:
    アイテムが先 → Slack の返事への大佐の 1 行（reply の出力）＋ DM の該当行に ⚠、アイテムにも 1 行（inbox）。
    Slack が先 → DM の該当行に ⚠（この部品）。アイテム側は持ち主のボットが watch-ask の手順で 1 行聞く。
  記録: 台帳（sent.jsonl）に via=item・noted、判断ログ owner_decisions に surface=watch_ask_sync の行。
        数え方は `stats --days 7`（土曜の見直し用）。

アイテムの番号は Mac ごと・ボットをまたいで一意（`orca bot item show <N>` はどこからでも読める。書き込みは持ち主のチャットだけ）。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import watch_ask_lib as lib  # noqa: E402

LOOK_BACK_DAYS = 8  # 問いを見に行く期間（ボタンの期限 7 日＋1）
SURFACE = "watch_ask_sync"
EDITOR_BOT = "001"  # まとめ DM を送る大佐。DM の編集はこのボットの回から


# ---------------------------------------------------------------- アイテムを読む


class ItemReader:
    """`orca bot item show <N> --json` を読む（1 回の実行の中では覚えておく）。読めない時は None。"""

    def __init__(self, runner: Any = None) -> None:
        self.runner = runner or subprocess.run
        self.cache: dict[str, dict[str, Any] | None] = {}

    def __call__(self, item: str) -> dict[str, Any] | None:
        if not str(item).isdigit():
            return None
        if item in self.cache:
            return self.cache[item]
        data = None
        try:
            r = self.runner(["orca", "bot", "item", "show", str(item), "--json"], capture_output=True, text=True, timeout=30)
            if r.returncode == 0:
                d = json.loads(r.stdout or "{}")
                res = d.get("result") if isinstance(d, dict) else None
                if isinstance(res, dict) and isinstance(res.get("item"), dict):
                    data = res
        except (OSError, subprocess.SubprocessError, ValueError):
            data = None
        self.cache[item] = data
        return data


def to_ms(iso: str) -> int | None:
    """台帳・表の時刻（2026-12-20T15:00:49+0900 / 2026-12-20T06:00:49+00:00）を epoch ミリ秒に。"""
    s = str(iso or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S%z",):
        try:
            return int(datetime.strptime(s[:24], fmt).timestamp() * 1000)
        except ValueError:
            pass
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def _norm(t: str) -> str:
    return unicodedata.normalize("NFKC", t or "").strip().replace(" ", "").replace("　", "")


def verdict(ask: dict[str, Any], data: dict[str, Any] | None, since_ms: int | None = None) -> dict[str, Any]:
    """問いを送った後のアイテムの様子。

    kind: unknown（読めない）/ open（まだ Needs you か、動きなし）/ answered（松野さんがアイテムで答えた）/
          closed（done・canceled）/ moved（松野さんの答え無しに Needs you でなくなった）
    answered の時は text（答えの言葉）・at（ミリ秒）・choice（Slack の選択肢の番号に当たれば）。
    """
    if not data:
        return {"kind": "unknown"}
    item = data.get("item") or {}
    status = str(item.get("status") or "")
    since = since_ms if since_ms is not None else (to_ms(str(ask.get("posted_at") or "")) or 0)
    events = sorted([e for e in data.get("events") or [] if isinstance(e, dict)], key=lambda e: e.get("at") or 0)
    asked = {e.get("id"): e for e in events if e.get("kind") == "commented" and isinstance((e.get("data") or {}).get("ask"), dict)}
    moved_at = None
    for e in events:
        at = int(e.get("at") or 0)
        if at < since:
            continue
        actor = (e.get("actor") or {}).get("kind")
        d = e.get("data") or {}
        if e.get("kind") == "commented" and actor == "owner" and d.get("answers"):
            text = str(d.get("text") or "").strip()
            q = asked.get(d.get("answers"))
            return {"kind": "answered", "text": text, "at": at, "status": status, "choice": map_choice(ask, text, q), "asked_at": (q or {}).get("at")}
        if e.get("kind") == "status" and d.get("from") == "needs_you" and moved_at is None:
            moved_at = at
    if status in ("done", "canceled"):
        return {"kind": "closed", "status": status}
    if moved_at is not None and status != "needs_you":
        return {"kind": "moved", "status": status, "at": moved_at}
    return {"kind": "open", "status": status}


def map_choice(ask: dict[str, Any], text: str, ask_event: dict[str, Any] | None) -> int | None:
    """アイテムの答え（言葉）を、Slack の問いの選択肢の番号に当てる。当たらなければ None（自由回答）。

    1) アイテムの問いが 1 つで、答えがその選択肢のどれかと同じ・選択肢の数が Slack と同じ → 同じ順番とみなす
    2) 答えの言葉と Slack の選択肢の言葉が、片方がもう片方を含む（1 つだけ当たる時）
    """
    opts = [str(o) for o in ask.get("options") or []]
    t = _norm(text)
    if ask_event:
        qs = ((ask_event.get("data") or {}).get("ask") or {}).get("questions") or []
        if len(qs) == 1:
            labels = [_norm(str(o.get("label") or "")) for o in qs[0].get("options") or []]
            if t in labels and len(labels) == len(opts):
                return labels.index(t) + 1
    hits = [i for i, o in enumerate(opts, 1) if _norm(o) and t and (_norm(o) in t or t in _norm(o))]
    return hits[0] if len(hits) == 1 else None


def compare(slack_choice: int | None, v: dict[str, Any]) -> str:
    """same（同じ）/ conflict（違う）/ unclear（アイテムの答えが自由回答で比べられない）。"""
    if v.get("choice") is None or slack_choice is None:
        return "unclear"
    return "same" if int(v["choice"]) == int(slack_choice) else "conflict"


def short(t: str, n: int = 20) -> str:
    t = " ".join(str(t or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


# ---------------------------------------------------------------- 判断ログ（owner_decisions・soft-fail）


def log_decision(kind: str, ask: dict[str, Any], **extra: Any) -> bool:
    """owner_decisions に 1 行（surface=watch_ask_sync）。失敗しても本線は止めない。

    kind: item_to_slack（アイテムの答えを Slack に反映）/ item_closed（アイテムが閉じた・進んだので取り下げ）/
          slack_to_item（Slack の答えをアイテムに反映）/ double_same / double_conflict / double_unclear（両方で答え）
    """
    try:
        lib.load_private_env()
        import jarvis_owner_decision_log as odl  # noqa: PLC0415

        payload = {"ask_id": ask.get("ask_id"), "kind": kind, "bot": ask.get("bot"), **{k: v for k, v in extra.items() if v is not None}}
        return odl.log_owner_decision(
            surface=SURFACE,
            action=kind,
            source="script",
            target_type="item",
            target_id=str(ask.get("item") or "-"),
            employee=str(ask.get("bot_name") or ask.get("bot") or ""),
            subject=lib.ask_question(ask)[:200],
            note=extra.get("note"),
            payload=payload,
            idem_key=f"{SURFACE}:{ask.get('ask_id')}:{kind}",
        )
    except Exception as e:  # noqa: BLE001
        print(f"owner_decisions soft-fail: {type(e).__name__}", file=sys.stderr)
        return False


Logger = Callable[..., Any]


def no_log(*_a: Any, **_k: Any) -> bool:
    """既定は書かない（テスト・dry-run）。本番の入口（main）だけ log_decision を渡す。"""
    return False


# ---------------------------------------------------------------- アイテム → Slack


def _recent(ask: dict[str, Any], now_ms: int) -> bool:
    p = to_ms(str(ask.get("posted_at") or ""))
    return p is None or now_ms - p <= LOOK_BACK_DAYS * 86400 * 1000


def plan(ledger: lib.Ledger, reader: Callable[[str], Any], now: float | None = None, only_queued: bool = False) -> list[dict[str, Any]]:
    """やる事の一覧。各要素 {ask, v, action}。action:
    answer（アイテムで答え済み → 印）/ withdraw（閉じた・進んだ → 取り下げ）/
    note_conflict・note_same・note_unclear（Slack の答えの後にアイテムでも答え → 書き足し・記録）
    """
    now_ms = int((time.time() if now is None else now) * 1000)
    out = []
    for a in ledger.asks().values():
        item = str(a.get("item") or "")
        if not item.isdigit() or not _recent(a, now_ms):
            continue
        queued = bool(a.get("queued")) and not a.get("ref")
        # 編集できる DM か：まとめ（大佐が送る）か、大佐の個別 DM。ほかのボットの個別 DM は大佐の回からは直せない
        editable = bool(a.get("digest_id")) or str(a.get("bot")) == EDITOR_BOT
        if only_queued and not queued:
            continue
        if a.get("state") == "open":
            v = verdict(a, reader(item))
            if v["kind"] == "answered":
                out.append({"ask": a, "v": v, "action": "answer", "queued": queued, "editable": editable})
            elif v["kind"] in ("closed", "moved"):
                out.append({"ask": a, "v": v, "action": "withdraw", "queued": queued, "editable": editable})
        elif a.get("state") == "answered" and not a.get("noted") and (a.get("last") or {}).get("via") in ("reply", "button"):
            # Slack で答え済み。後からアイテムでも答えが来たか
            v = verdict(a, reader(item))
            if v["kind"] != "answered":
                continue
            s_at = to_ms(str((a.get("last") or {}).get("at") or ""))
            if s_at is not None and v["at"] < s_at:
                continue  # アイテムが先（Slack の返事の時に reply／inbox が扱う）
            if s_at is not None and v.get("asked_at") and v["asked_at"] > s_at:
                continue  # Slack の答えの後にボットが新しく聞いた問いへの答え（別の判断）
            out.append({"ask": a, "v": v, "action": "note_" + compare((a.get("last") or {}).get("choice"), v), "queued": False, "editable": editable})
    return out


def _withdraw_reason(v: dict[str, Any]) -> str:
    return "アイテムが閉じた" if v["kind"] == "closed" else "アイテムで済み（Needs you でない）"


def execute(steps: list[dict[str, Any]], ledger: lib.Ledger, *, runner: Any = None, dry_run: bool = False, logger: Logger | None = None, out=print) -> dict[str, int]:
    """plan の一覧を実行する。DM の編集は orca slack edit（大佐のチャット・定時の回から）。"""
    logger = logger or no_log
    n = {"answered": 0, "withdrawn": 0, "noted": 0, "failed": 0}
    for s in steps:
        a, v = s["ask"], s["v"]
        tag = f"{a['ask_id']} {lib.ask_tag(a)}"
        if not s.get("editable", True) and not s.get("queued") and not dry_run and s["action"] in ("answer", "withdraw"):
            # ほかのボットの個別 DM：台帳だけ進める（AI を起こさない）
            label = short(v.get("text") or "")
            if s["action"] == "answer":
                _record_anyway(ledger, a, "answered", "ほかのボットの個別 DM", via="item", choice=None, label=label, item_choice=v.get("choice"))
                logger("item_to_slack", a, note=f"アイテムで回答: {label}（DM は持ち主のボットの物で直さず）")
                n["answered"] += 1
            else:
                _record_anyway(ledger, a, "withdrawn", "ほかのボットの個別 DM", via="item", reason=_withdraw_reason(v))
                logger("item_closed", a, note=_withdraw_reason(v))
                n["withdrawn"] += 1
            out(f"{tag}: 台帳だけ済みに（ほかのボットの個別 DM）")
            continue
        if s["action"] == "answer":
            # 印には松野さんがアイテムに書いた言葉を出す（選択肢の番号は比べるためだけに覚える）
            label = short(v.get("text") or "")
            res, msg = lib.apply_mark(ledger, a, "answered", choice=None, label=label, via="item", runner=runner, dry_run=dry_run)
            if res == "marked" and v.get("choice"):
                ledger.append({"ask_id": a["ask_id"], "event": "item_choice", "choice": v["choice"], "at": lib.now_iso()})
            out(f"{tag}: アイテムで回答済み「{label}」→ {msg if res != 'dry_run' else '（試し）' + msg.splitlines()[0]}")
            if res == "marked":
                n["answered"] += 1
                logger("item_to_slack", a, note=f"アイテムで回答: {label}", queued=s.get("queued"))
            elif res in ("edit_failed", "no_ref"):
                n["failed"] += 1
                if not dry_run:
                    _record_anyway(ledger, a, "answered", msg, via="item", choice=v.get("choice"), label=label)
                    logger("item_to_slack", a, note=f"アイテムで回答: {label}（DM の印は付かず）")
        elif s["action"] == "withdraw":
            reason = _withdraw_reason(v)
            res, msg = lib.apply_mark(ledger, a, "withdrawn", reason=reason, via="item", runner=runner, dry_run=dry_run)
            out(f"{tag}: {reason} → {msg if res != 'dry_run' else '（試し）'}")
            if res == "marked":
                n["withdrawn"] += 1
                logger("item_closed", a, note=reason, queued=s.get("queued"))
            elif res in ("edit_failed", "no_ref"):
                n["failed"] += 1
                if not dry_run:
                    _record_anyway(ledger, a, "withdrawn", msg, via="item", reason=reason)
        else:
            kind = s["action"][5:]
            last = a.get("last") or {}
            opts = a.get("options") or []
            ch = last.get("choice")
            first = f"{ch}{opts[ch - 1]}" if isinstance(ch, int) and 1 <= ch <= len(opts) else str(last.get("label") or "")
            later = short(v.get("text") or "")
            note = (
                f"⚠ 後でアイテムに「{later}」。先の「{first}」で進めています（変えるならアイテムで一言）"
                if kind == "conflict"
                else f"アイテムでも「{later}」と回答"
            )
            if kind == "conflict":
                res, msg = lib.annotate(ledger, a, note, kind, runner=runner, dry_run=dry_run)
            else:
                res, msg = ("dry_run", note) if dry_run else ("noted", "台帳にだけ残す")
                if not dry_run:
                    ledger.append({"ask_id": a["ask_id"], "event": "noted", "kind": kind, "note": "", "at": lib.now_iso()})
            out(f"{tag}: 両方で答え（{kind}）→ {msg.splitlines()[0] if msg else ''}")
            if res in ("noted", "edit_failed", "no_ref"):
                n["noted"] += 1
                logger(f"double_{kind}", a, note=f"Slack 先「{first}」／アイテム後「{later}」", first="slack")
    return n


def _record_anyway(ledger: lib.Ledger, ask: dict[str, Any], state: str, msg: str, **kw: Any) -> None:
    """DM を直せなかった（別のボットの個別 DM・参照なし）時も、台帳の状態は進める。
    次の回で同じ物を何度も試さない・後から来た Slack の返事を「もう済み」と扱えるように。"""
    ledger.append({"ask_id": ask["ask_id"], "event": state, "at": lib.now_iso(), **kw, "edit_error": msg[:200]})


def settle_queued(ledger: lib.Ledger, reader: Callable[[str], Any], *, logger: Logger | None = None, out=print) -> int:
    """まとめ待ち（まだ送っていない）の問いで、アイテムで済んだ物を待ち行列から外す。Slack に触れない。外した数。"""
    steps = plan(ledger, reader, only_queued=True)
    n = execute(steps, ledger, logger=logger, out=out)
    return n["answered"] + n["withdrawn"]


def precheck(ledger: lib.Ledger | None = None, reader: Callable[[str], Any] | None = None, *, logger: Logger | None = None, out=print) -> int:
    """AI なし。待ち行列の分は済ませ、DM の編集が要る物がある時だけ 0（大佐の回を起こす）。"""
    ledger = ledger or lib.Ledger()
    reader = reader or ItemReader()
    done = settle_queued(ledger, reader, logger=logger, out=out)
    steps = plan(ledger, reader)
    loud = lambda s: s["action"] in ("answer", "withdraw", "note_conflict") and s.get("editable", True) and str(s["ask"].get("ref") or "").startswith("slack:")  # noqa: E731
    rest = [s for s in steps if loud(s)]
    quiet = [s for s in steps if not loud(s)]
    if quiet:  # 書き足し無し（記録だけ）は AI を起こさずここで済ませる
        execute(quiet, ledger, logger=logger, out=out)
    out(f"待ち行列から外した {done} 件・DM の印が要る {len(rest)} 件")
    return 0 if rest else 1


def apply(ledger: lib.Ledger | None = None, reader: Callable[[str], Any] | None = None, *, runner: Any = None, dry_run: bool = False, logger: Logger | None = None, out=print) -> int:
    ledger = ledger or lib.Ledger()
    reader = reader or ItemReader()
    n = execute(plan(ledger, reader), ledger, runner=runner, dry_run=dry_run, logger=logger, out=out)
    out(f"印 {n['answered']} 件・取り下げ {n['withdrawn']} 件・両方で答え {n['noted']} 件・失敗 {n['failed']} 件")
    return 3 if n["failed"] else 0


# ---------------------------------------------------------------- Slack の答えが後から来た時（reply／inbox から使う）


def item_first(ask: dict[str, Any], slack_choice: int, reader: Callable[[str], Any], slack_at_ms: int | None = None) -> tuple[str, dict[str, Any]] | None:
    """Slack の答えより先に、アイテムで答えが入っていたか。入っていれば (same/conflict/unclear, verdict)。無ければ None。"""
    item = str(ask.get("item") or "")
    if not item.isdigit():
        return None
    v = verdict(ask, reader(item))
    if v["kind"] != "answered":
        return None
    if slack_at_ms is not None and v["at"] > slack_at_ms:
        return None
    return compare(slack_choice, v), v


def second_answer_line(letter: str, kind: str, v: dict[str, Any], slack_label: str) -> str:
    """アイテムが先で、Slack の答えが後から来た時の 1 行（大佐が DM のスレッドに返す）。"""
    first = short(v.get("text") or "")
    if kind == "conflict":
        return f"{letter} は先にアイテムで「{first}」と回答済み。そちらを正とし「{short(slack_label, 12)}」は使いません（変えるならアイテムで一言）"
    return f"{letter} は先にアイテムで「{first}」と回答済み（同じ扱い）"


# ---------------------------------------------------------------- 数える（土曜の見直し）


def stats(ledger: lib.Ledger | None = None, days: float = 7, now: float | None = None, out=print) -> dict[str, int]:
    ledger = ledger or lib.Ledger()
    since = int(((time.time() if now is None else now) - days * 86400) * 1000)
    c = {"item_to_slack": 0, "item_closed": 0, "slack_to_item": 0, "double_same": 0, "double_conflict": 0, "double_unclear": 0}
    if ledger.path.is_file():
        for raw in ledger.path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(raw)
            except ValueError:
                continue
            if (to_ms(str(r.get("at") or "")) or 0) < since:
                continue
            ev, via = r.get("event"), r.get("via")
            if ev == "answered" and via == "item":
                c["item_to_slack"] += 1
            elif ev == "withdrawn" and via == "item":
                c["item_closed"] += 1
            elif ev == "synced_to_item":
                c["slack_to_item"] += 1
            elif ev == "noted" and r.get("kind") in ("same", "conflict", "unclear"):
                c["double_" + r["kind"]] += 1
    out(
        f"直近{days:g}日: アイテム→Slack {c['item_to_slack']}件・取り下げ {c['item_closed']}件・Slack→アイテム {c['slack_to_item']}件"
        f"・両方で答え {c['double_same'] + c['double_conflict'] + c['double_unclear']}件（違う {c['double_conflict']}件）"
    )
    return c


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("precheck")
    p = sub.add_parser("apply")
    p.add_argument("--dry-run", action="store_true", help="DM を直さず、直した後の文を出すだけ（台帳も変えない）")
    s = sub.add_parser("stats")
    s.add_argument("--days", type=float, default=7)
    a = ap.parse_args(argv)
    if a.cmd == "precheck":
        return precheck(logger=log_decision)
    if a.cmd == "apply":
        return apply(dry_run=a.dry_run, logger=no_log if a.dry_run else log_decision)
    stats(days=a.days)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
