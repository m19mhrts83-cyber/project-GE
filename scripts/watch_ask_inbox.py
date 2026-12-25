#!/usr/bin/env python3
"""判断 DM のボタンで押された選択を、Orca のボットへ届ける（2026-12-09・試行）。

`orca bot item comment` はボットのチャットからしか打てない（precheck やターミナルからは断られる。
precheck は Orca 1.4.323 から、その定時のボットとして動くので打てる見込み → 下の deliver が使える）。
そこで 2 段にする:
  1. check（AI なし・ボットの定時 automation の --precheck）:
       watch_ask_picks にこのボットの未届けがあれば exit 0（回を起こす）、無ければ exit 1（回を飛ばす）
  2. ボットの回（チャット）で:
       pending  未届けを 1 行ずつ JSON で出す
       → 各行を `orca bot item comment <item> --text "…"` してから
       done <ask_id> --note "<結果>"  届けた印（同じ行は二度届けない）
         あわせて元の DM を「✅ 回答済み：<番号> <選択肢>（ボタン）」に直し ✅ を付ける（2026-12-10）。
         orca slack edit/react はボットのチャットからしか打てないので、precheck ではなくここで付ける。
         DM の印が付かなくても届けた印は残る（出力に「DM の印: …」と分けて書く）。--no-mark で付けない。

  deliver（2026-12-12・AI なしの受け取り）:
       precheck に `deliver --bot <ID>` を置くと、未届けを item へコメント（必要なら In progress）→done まで
       自分で行う。全部届けば exit 1＝AI を起こさない。届けられない物が残る時だけ exit 0（今の形に落ちる）:
       ・orca が「ボットのチャット以外は書けない」と断る時（設定 blocked_markers）→ すぐ exit 0
       ・それ以外の失敗が max_failures 回（既定 3）続いた時 → exit 0
       設定は config/watch_ask_inbox.json（WATCH_ASK_INBOX_CONFIG で差し替え）。

  例（大佐・5分おき）:
    orca automations create --bot 001 --name "判断ボタンの受け取り" --trigger "*/5 * * * *" \
      --runs-in chat --precheck "python3 <repo>/scripts/watch_ask_inbox.py check --bot 001" \
      --prompt "python3 <repo>/scripts/watch_ask_inbox.py pending --bot 001 の各行を…"
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import watch_ask_lib as lib  # noqa: E402
import watch_ask_sync as sync  # noqa: E402
import watch_ask_triage as triage  # noqa: E402


DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "watch_ask_inbox.json"
DEFAULTS = {
    "comment_command": ["orca", "bot", "item", "comment", "{item}", "--text", "{text}"],
    "status_command": ["orca", "bot", "item", "set", "{item}", "--status", "in-progress"],
    "set_in_progress": True,
    "max_failures": 3,
    "command_timeout_sec": 60,
    "blocked_markers": ["Only a bot writes items"],
}


def load_config(path: Path | None = None) -> dict:
    p = path or Path(os.environ.get("WATCH_ASK_INBOX_CONFIG") or DEFAULT_CONFIG)
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def fail_state_path() -> Path:
    return lib.ledger_path().parent / "inbox_failures.json"


def _load_fails(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_fails(path: Path, d: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def _run(cmd: list[str], runner, timeout: int) -> tuple[int, str]:
    try:
        r = runner(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, type(e).__name__
    return r.returncode, ((r.stderr or "") + (r.stdout or "")).strip()[:200]


def _fmt(tpl: list[str], **kw: str) -> list[str]:
    return [t.format(**kw) for t in tpl]


def deliver(bot: str, picks, cfg: dict, runner=None, fails_path: Path | None = None, ledger=None, mark_runner=None, closer=None, reader=None, logger=None) -> int:
    """未届けを アイテムへコメント→done。0＝AI を起こす（届けられない物が残る）、1＝全部届いた／待ち（AI 不要）。

    冪等: コメントが通ってから done。done に失敗した行は次の回で再度 done だけ試す（コメントは二度打たない）。
    ボットのチャット以外では orca が書き込みを断る（blocked_markers）→ 失敗回数に数えず 0 で AI の回へ落とす。
    """
    runner = runner or subprocess.run
    fails_path = fails_path or fail_state_path()
    fails = _load_fails(fails_path)
    timeout = int(cfg.get("command_timeout_sec") or 60)
    max_fail = int(cfg.get("max_failures") or 3)
    wake = False
    for row in picks.pending(bot):
        aid = str(row.get("ask_id"))
        item = str(row.get("item") or "")
        st = fails.get(aid, {})
        first = None if st.get("commented") else item_answered_first(row, ledger, reader)
        if first and settle_second(row, first[0], first[1], picks, ledger, runner, cfg, logger):
            print(f"{aid}: アイテムの答えが先（{first[0]}）。Slack の答えは使わない")
            continue
        if item.isdigit() and not st.get("commented"):
            rc, out = _run(_fmt(cfg["comment_command"], item=item, text=comment_text(row)), runner, timeout)
            if rc != 0:
                if any(m in out for m in cfg.get("blocked_markers") or []):
                    print(f"{aid}: ここからは書けない（ボットの回で届ける）")
                    wake = True
                    continue
                n = int(st.get("n", 0)) + 1
                fails[aid] = {**st, "n": n, "last": out[:80]}
                print(f"{aid}: 届け失敗 {n}/{max_fail}")
                if n >= max_fail:
                    wake = True
                continue
            st = {**st, "commented": True}
            fails[aid] = st
            if cfg.get("set_in_progress"):
                _run(_fmt(cfg["status_command"], item=item), runner, timeout)  # 状態は付け足し（失敗しても届けは済み）
            a_ = (ledger or lib.Ledger()).find(aid)
            if a_:
                (ledger or lib.Ledger()).append({"ask_id": aid, "event": "synced_to_item", "item": item, "at": lib.now_iso()})
                (logger or sync.no_log)("slack_to_item", a_, note=f"Slack で答え: {row.get('choice')} {row.get('choice_label')}")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            done = picks.mark_delivered(aid, f"item {item} に記録（AIなし）", now)
        except OSError:
            wake = wake or int(st.get("n", 0)) >= max_fail
            continue
        fails.pop(aid, None)
        if done:
            try:
                print(f"{aid}: 届けた。DM の印: {mark_dm(done if isinstance(done, dict) else {'ask_id': aid}, ledger, mark_runner)}")
                _print_desk(close_desk(done if isinstance(done, dict) else {"ask_id": aid}, ledger, closer))
            except OSError:
                print(f"{aid}: 届けた（DM の印は付かず）")
    _save_fails(fails_path, fails)
    return 0 if wake else 1


def comment_text(row: dict) -> str:
    # 2026-12-20（アイテム567）: 返信・ボタンのどちらも Slack からの答え
    return f"Slack で答え: {row.get('choice')} {row.get('choice_label')}（{row.get('picked_at', '')}・ask_id={row.get('ask_id')}）"


def item_answered_first(row: dict, ledger: lib.Ledger | None, reader) -> tuple[str, dict] | None:
    """Slack の答えより先に、アイテムで松野さんが答えていたか（アイテム567）。読めない時は None（今までどおり届ける）。"""
    if reader is None:
        return None
    try:
        ask = (ledger or lib.Ledger()).find(str(row.get("ask_id") or ""))
        if not ask:
            return None
        choice = int(row.get("choice") or 0) or None
        return sync.item_first(ask, choice or 0, reader, sync.to_ms(str(row.get("picked_at") or "")))
    except Exception:  # noqa: BLE001
        return None


def second_text(row: dict, kind: str, v: dict) -> str:
    """アイテムが先・Slack が後の時にアイテムへ残す 1 行。違う時だけ知らせの形。"""
    first = sync.short(v.get("text") or "")
    if kind == "conflict":
        return f"⚠ Slack でも「{row.get('choice')} {row.get('choice_label')}」と答えが来ました。先のアイテムの答え「{first}」を正とし、Slack の答えは使いません（変えるならここで一言）"
    return f"Slack でも答えが来ました（{row.get('choice')} {row.get('choice_label')}）。先のアイテムの答え「{first}」で進めます"


def settle_second(row: dict, kind: str, v: dict, picks, ledger: lib.Ledger | None, cmd_runner, cfg: dict, logger=None) -> bool:
    """アイテムが先の答えを処理する（ボットのチャットから）。コメント→届けた印→記録。コメントできなければ False。"""
    item = str(row.get("item") or "")
    if kind != "same":  # 同じ答えならコメントしない（記録だけ）
        rc, _ = _run(_fmt(cfg["comment_command"], item=item, text=second_text(row, kind, v)), cmd_runner or subprocess.run, int(cfg.get("command_timeout_sec") or 60))
        if rc != 0:
            return False
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    picks.mark_delivered(str(row.get("ask_id")), f"item {item} はアイテムの答えが先（{kind}）", now)
    ledger = ledger or lib.Ledger()
    ask = ledger.find(str(row.get("ask_id") or ""))
    if ask:
        ledger.append({"ask_id": ask["ask_id"], "event": "noted", "kind": kind, "note": "", "at": lib.now_iso()})
        (logger or sync.no_log)(f"double_{kind}", ask, note=f"アイテム先「{sync.short(v.get('text') or '')}」／Slack 後「{row.get('choice')} {row.get('choice_label')}」", first="item")
    return True


def to_in_progress(row: dict, ledger: lib.Ledger | None, reader, cmd_runner, cfg: dict, logger=None) -> str:
    """届けたアイテムがまだ Needs you なら In progress に移す（ボットのチャットから）。台帳・判断ログに残す。"""
    item = str(row.get("item") or "")
    if not item.isdigit():
        return ""
    moved = ""
    data = reader(item) if reader else None
    if data and (data.get("item") or {}).get("status") == "needs_you":
        rc, out = _run(_fmt(cfg["status_command"], item=item), cmd_runner or subprocess.run, int(cfg.get("command_timeout_sec") or 60))
        moved = "Needs you から In progress へ" if rc == 0 else f"状態は変えられず（{out[:60]}）"
    ledger = ledger or lib.Ledger()
    ask = ledger.find(str(row.get("ask_id") or ""))
    if ask:
        ledger.append({"ask_id": ask["ask_id"], "event": "synced_to_item", "item": item, "at": lib.now_iso()})
        (logger or sync.no_log)("slack_to_item", ask, note=f"Slack で答え: {row.get('choice')} {row.get('choice_label')}")
    return moved


def close_desk(row: dict, ledger: lib.Ledger | None = None, closer=None) -> tuple[str, str]:
    """答えた DM に判断デスクの行の紐付けがちょうど 1 つあれば、その行を「回答済み」にする。
    紐付け無し・2 つ以上は何もしない（行はそのまま）。失敗しても届けは済んでいるので例外にしない。"""
    ledger = ledger or lib.Ledger()
    try:
        ask = ledger.find(str(row.get("ask_id") or ""))
        return (closer or triage.close_for_candidates)(
            triage.candidates_for_ask(ask), via="button", item=str((ask or {}).get("item") or row.get("item") or "")
        )
    except Exception as e:  # noqa: BLE001
        return "error", f"判断デスクの行は閉じず（{type(e).__name__}）"


def _print_desk(res: tuple[str, str]) -> None:
    if res[0] != "no_link":
        print(f"  判断デスクの行: {res[1]}")


def mark_dm(row: dict, ledger: lib.Ledger | None = None, runner=None) -> str:
    """届けた行の元 DM に「✅ 回答済み」を付ける。結果は 1 行の説明（失敗しても例外にしない）。"""
    ledger = ledger or lib.Ledger()
    ask = ledger.find(str(row.get("ask_id") or ""))
    if not ask:
        return "台帳に無い DM（この仕組みより前に送った）ので印は付けない"
    try:
        choice = int(row.get("choice") or 0) or None
    except (TypeError, ValueError):
        choice = None
    _, msg = lib.apply_mark(ledger, ask, "answered", choice=choice, label=str(row.get("choice_label") or ""), via="button", runner=runner)
    return msg


def main(argv: list[str] | None = None, picks: lib.Picks | None = None, ledger: lib.Ledger | None = None, runner=None, cfg: dict | None = None, fails_path: Path | None = None, cmd_runner=None, closer=None, reader=None, logger=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "pending", "deliver"):
        p = sub.add_parser(name)
        p.add_argument("--bot", required=True)
    d = sub.add_parser("done")
    d.add_argument("ask_id")
    d.add_argument("--note", default="item comment")
    d.add_argument("--no-mark", action="store_true", help="元の DM に ✅ の印を付けない")
    a = ap.parse_args(argv)

    if picks is None:
        # 本番の時だけアイテムを読む（テストは reader を渡す）
        reader = reader or sync.ItemReader()
        logger = logger or sync.log_decision
        lib.load_private_env()
        try:
            picks = lib.Picks()
        except RuntimeError:
            print("Supabase の設定が無い", file=sys.stderr)
            return 2  # check でも 0 以外＝回を起こさない

    try:
        if a.cmd == "check":
            n = len(picks.pending(a.bot))
            print(f"未届け {n} 件")
            return 0 if n else 1
        if a.cmd == "deliver":
            # 定時の事前チェックで使う（AI なし）。exit 0 の時だけ回（AI）が起きる
            return deliver(a.bot, picks, cfg or load_config(), cmd_runner, fails_path, ledger, runner, closer, reader, logger)
        if a.cmd == "pending":
            for row in picks.pending(a.bot):
                first = item_answered_first(row, ledger, reader)
                if first and settle_second(row, first[0], first[1], picks, ledger, cmd_runner, cfg or load_config(), logger):
                    continue  # アイテムの答えが先。コメントと届けた印は済ませた（ボットは何もしない）
                print(json.dumps({**row, "comment": comment_text(row)}, ensure_ascii=False))
            return 0
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        row = picks.mark_delivered(a.ask_id, a.note, now)
        print("届けた印を付けた" if row else "もう届け済みか、見つからない")
        if row:
            moved = to_in_progress(row if isinstance(row, dict) else {"ask_id": a.ask_id}, ledger, reader, cmd_runner, cfg or load_config(), logger)
            if moved:
                print(f"アイテム: {moved}")
        if row and not a.no_mark:
            print(f"DM の印: {mark_dm(row if isinstance(row, dict) else {'ask_id': a.ask_id}, ledger, runner)}")
        if row:
            _print_desk(close_desk(row if isinstance(row, dict) else {"ask_id": a.ask_id}, ledger, closer))
        return 0 if row else 1
    except ValueError as e:
        print(f"引数が正しくない: {e}", file=sys.stderr)
        return 2
    except OSError as e:  # urllib のエラー（URLError は OSError）
        print(f"Supabase に届かない: {type(e).__name__}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
