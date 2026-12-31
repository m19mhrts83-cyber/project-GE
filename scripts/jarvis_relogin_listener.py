#!/usr/bin/env python3
"""再ログイン依頼の待ち受け（アイテム321 P2・設計案 N11〜N13）。AI は呼ばない。

launchd から 1 分ごとに --once で動かす想定（依頼が無ければ Supabase を 1 回読んで終わる）。
1 周でやること:
  1. 期限切れの依頼を閉じる（画像・答えを消す。何も送らない）
  2. 知らせを出す（7:00〜22:00・夜の分は朝。まとめは朝夕に 1 行だけ）
  3. 松野さんが［今やる］を押した依頼（start_requested）を 1 件だけ始める
     - 台帳の上限（1 サイト 1 日 2 回・停止中）を守る。夜でも「押した時が在席」なので夜間は理由にしない
     - 押されていない依頼は何も始めない

サイトごとの実行（attempt）は差し替え式。いまは Zaim の連携更新（jarvis_zaim_bank_sync_manual.py）。
  python scripts/jarvis_relogin_listener.py --once [--dry-run]
"""
from __future__ import annotations

import argparse
import fcntl
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_relogin_audit as audit  # noqa: E402
import jarvis_relogin_ledger as ledger  # noqa: E402
import jarvis_relogin_requests as req  # noqa: E402
from jarvis_relogin_human import HumanChannel  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"
if not PY.is_file():
    PY = Path(sys.executable)

# attempt(request, human) -> "passed" | "retry" | "failed"
Attempt = Callable[[dict[str, Any], HumanChannel], str]


def attempt_zaim(request: dict[str, Any], human: HumanChannel) -> str:
    """Zaim の連携更新をもう一度。入力欄は子プロセスが request-id で依頼の行に出す。"""
    import yaml

    cfg_path = REPO / "config" / "zaim_bank_sync_watch.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    acc = next((a for a in cfg.get("accounts") or [] if isinstance(a, dict) and a.get("id") == request.get("site")), None)
    if not acc or not acc.get("match"):
        return "failed"
    rc = subprocess.call(
        [str(PY), str(REPO / "scripts" / "jarvis_zaim_bank_sync_manual.py"), "--names", str(acc["match"]),
         "--headless", "--ignore-automation", "--try-otp", "--lock-wait", "180", "--request-id", request["id"]],
        cwd=str(REPO),
    )
    return {0: "passed", 3: "retry"}.get(rc, "failed")


def apply_manual_choices(store: req.Store) -> int:
    """松野さんが「このサイトは手動」を選んだ依頼を、台帳の停止に反映する（N17→次回の基準）。

    選んだ事実だけを記録する。理由は松野さんが述べた時だけ別に残す（AI で補わない）。
    解除は松野さんの選択（ledger.clear_stop）。
    """
    n = 0
    for r in store.list(("manual",)):
        if r.get("result"):
            continue
        ledger.stop(r["site"], "owner_manual")
        store.update(r["id"], {"result": "manual_applied"})
        audit.record("owner_choice", site=r["site"], step="N17", actor="human", result="manual", reason="owner_manual")
        n += 1
    return n


def run_once(
    store: req.Store,
    attempt: Attempt,
    *,
    now: datetime | None = None,
    poster: req.Poster | None = None,
    dry_run: bool = False,
    human_factory: Callable[[req.Store, str], HumanChannel] | None = None,
) -> dict[str, Any]:
    now = now or req.now_jst()
    out: dict[str, Any] = {"expired": 0, "notice": {}, "started": 0}
    if dry_run:
        out["open"] = [{"site": r["site"], "state": r["state"], "kind": r["kind"]} for r in store.list(req.OPEN_STATES)]
        return out
    out["expired"] = req.expire_stale(store, now)
    out["notice"] = req.notice_cycle(store, now=now, poster=poster)
    out["manual"] = apply_manual_choices(store)
    starts = store.list(("start_requested",))
    if not starts:
        return out
    r = starts[0]  # 1 周に 1 件（ブラウザ・ロックを重ねない）
    site = r["site"]
    dec = ledger.check(site, now=now, enforce_night=False)
    if not dec.ok:
        store.update(r["id"], {"state": "failed", "result": "limit", "prompt_image": None, "answer": None})
        audit.record("request_start", site=site, step="N13", actor="program", result="skipped", reason=dec.reason)
        out["blocked"] = dec.reason
        return out
    store.update(r["id"], {"state": "running"})
    audit.record("request_start", site=site, step="N13", actor="program", result="ok", reason=r.get("kind", ""))
    human = (human_factory or (lambda s, rid: HumanChannel(s, rid)))(store, r["id"])
    try:
        outcome = attempt(r, human)
    except Exception as e:  # 失敗は理由の種類だけ残す
        audit.record("request_finish", site=site, step="N13", actor="program", result="failed", reason=type(e).__name__)
        outcome = "failed"
    cur = store.get(r["id"]) or {}
    if cur.get("state") in ("running", "awaiting_input", "input_received"):  # 子が閉じていなければここで閉じる
        human.finish(outcome)
    audit.record("request_finish", site=site, step="N13", actor="program", result="ok" if outcome == "passed" else "failed", reason=outcome)
    out["started"] = 1
    out["outcome"] = outcome
    return out


def consent_morning() -> int:
    """朝(7時以降の最初の周)に、Zaim 連携の同意の台帳から出す行を #ai-hub へ 1 回（アイテム822 段3）。

    台帳が無い・読めない・出す行が無い時は何もしない。失敗しても再ログインの処理は止めない。
    """
    try:
        import jarvis_zaim_consent_ledger as consent

        ledger = consent.load_ledger()
        n = consent.post_morning(ledger, consent._load_cfg(), req.now_jst(), req.slack_poster)
        if n:
            consent.save_ledger(ledger)
        return n
    except Exception:  # noqa: BLE001 — 台帳側の不具合で再ログインの知らせを止めない
        return -1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true", default=True)
    ap.add_argument("--dry-run", action="store_true", help="状態を読むだけ（閉じない・知らせない・始めない）")
    args = ap.parse_args(argv)
    lock = audit.state_dir() / "relogin_listener.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print(json.dumps({"ok": True, "note": "another listener is running"}))
            return 0
        try:
            store = req.SupabaseStore()
        except RuntimeError as e:
            print(json.dumps({"ok": False, "reason": str(e)}))
            return 0
        res = run_once(store, attempt_zaim, dry_run=args.dry_run)
        if not args.dry_run:
            res["consent_morning"] = consent_morning()
        print(json.dumps({"ok": True, **res}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
