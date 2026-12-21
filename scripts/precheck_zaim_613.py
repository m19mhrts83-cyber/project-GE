#!/usr/bin/env python3
"""定時「613 Zaim鮮度・二重取込の見張り（毎日13:00）」の事前チェック（アイテム520）。

613 の試運転（scripts/jarvis_zaim_freshness_613.py trial・読むだけ）を1回流し、前回の結果
（~/.jarvis_state/613/latest.json）と比べる。変化が無い日は AI を起こさない。

起こす理由（どれか1つで起こす）:
  failures            試運転の failures が1件以上（CSV が読めない等）
  import_failed       直近の取込（zaim_csv_weekly.json）が失敗
  fresh_new:<種類>     鮮度の問題が新しく出た（前回に無かった種類。古い・読めない・CSV の遅れ など）
  fresh_up:<名前>      鮮度の問題の件数が前回より増えた（stale=遅れ・missing=未検出・link_broken=連携切れ）
  stale_id_new        遅れの口座が入れ替わった（前回に無い印が出た。件数が同じでも起こす）
  dup_b_up            二重取込の候補（型B・未判断）が前回より増えた
  csv_ng              CSV の検証が ng（列不足・行なし・行数が1割超減った）
読めない・形が変わった時も起こす（error=…）:
  prev                前回の結果が無い・読めない・形が違う（初回もここ。1回起こして基準を作る）
  trial               試運転が動かない・時間切れ・出力が JSON でない
  shape               試運転の結果に要る項目が無い
  unverified:<元>      元のファイルが読めない（鮮度・取込・CSV）
前回と同じ問題だけ（例: 連携切れ3・遅れ1 が続いている）なら見送り。同日同額の候補数の増減では起こさない
（取引が増えれば自然に増えるため。最後の行に数だけ出す）。
停止スイッチ（JARVIS_ZAIM_FRESHNESS_613_DISABLE=1）で試運転が何もしなかった日は見送り。

終了コード: 0=AI を起こす 1=見送り
最後の行: seen=<CSV の行数> new=<起こす理由の数> [reasons=...] [error=...] status=.. type_b=.. same_day=..
          link_broken=.. stale=.. missing=.. import=..
書く物: 613 の試運転が自分の記録（~/.jarvis_state/613/runs・latest.json・daily_log.jsonl）を残すだけ。
AI を呼ばない・外へ送らない・Zaim／Supabase／本番の表に書かない。標準ライブラリのみ。60秒以内（試運転は50秒で打ち切る）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
TRIAL = REPO / "scripts" / "jarvis_zaim_freshness_613.py"
DEFAULT_STATE = Path(os.environ.get("ZAIM613_STATE_DIR", Path.home() / ".jarvis_state" / "613"))
TIMEOUT_SEC = 50
TRIGGER = "定時（事前チェック）"
COUNTS = (("stale", "遅れ"), ("missing", "未検出"), ("link_broken", "連携切れ"))


def run_trial_subprocess(state_dir: Path) -> dict[str, Any]:
    r = subprocess.run([sys.executable, str(TRIAL), "trial", "--json", "--trigger", TRIGGER,
                        "--state-dir", str(state_dir)],
                       capture_output=True, text=True, timeout=TIMEOUT_SEC, cwd=str(REPO))
    d = json.loads(r.stdout)
    if not isinstance(d, dict):
        raise ValueError("試運転の出力の形が違う")
    return d


def load_prev(state_dir: Path) -> dict[str, Any] | None:
    try:
        d = json.loads((state_dir / "latest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _step(result: dict[str, Any], name: str) -> dict[str, Any] | None:
    for s in result.get("steps") or []:
        if isinstance(s, dict) and s.get("step") == name:
            return s
    return None


def facts(result: dict[str, Any]) -> dict[str, Any]:
    """比べる材料を抜き出す。要る項目が無ければ ValueError（形が変わった）。"""
    s = result.get("summary")
    fr = _step(result, "freshness")
    if not isinstance(s, dict) or fr is None or "failures" not in s:
        raise ValueError("結果に summary・freshness が無い")
    acc = fr.get("accounts") or {}
    kinds = set()
    if fr.get("bank_sync") in ("old", "unverified"):
        kinds.add("bank_sync_" + fr["bank_sync"])
    if fr.get("online_accounts") in ("old", "unverified"):
        kinds.add("online_" + fr["online_accounts"])
    if s.get("csv_check") == "stale":
        kinds.add("csv_lag")
    counts = {"stale": acc.get("stale"), "missing": acc.get("missing"), "link_broken": fr.get("online_link_broken")}
    for k, v in counts.items():
        if isinstance(v, int) and v > 0:
            kinds.add(k)
    return {
        "status": result.get("status"),
        "failures": list(s.get("failures") or []),
        "csv_rows": s.get("csv_rows") or 0,
        "csv_found": bool(s.get("csv_found")),
        "csv_check": s.get("csv_check"),
        "import": s.get("csv_import_last_run"),
        "fresh_verdict": fr.get("verdict"),
        "kinds": kinds,
        "counts": {k: (v if isinstance(v, int) else 0) for k, v in counts.items()},
        "stale_ids": set(fr.get("stale_ids") or []),
        "type_b": s.get("dup_type_b"),
        "same_day": s.get("dup_same_day_same_amount"),
    }


def compare(cur: dict[str, Any], prev: dict[str, Any] | None) -> tuple[list[str], list[str]]:
    """(起こす理由, 読めない理由)。"""
    reasons: list[str] = []
    errors: list[str] = []
    if cur["failures"]:
        reasons.append("failures")
    if cur["import"] == "last_run_failed":
        reasons.append("import_failed")
    if cur["csv_check"] == "ng":
        reasons.append("csv_ng")
    if cur["fresh_verdict"] == "unverified":
        errors.append("unverified:freshness")
    if cur["import"] == "unverified":
        errors.append("unverified:import")
    if not cur["csv_found"] or cur["csv_check"] in (None, "unverified"):
        errors.append("unverified:csv")
    if prev is None:
        errors.append("prev")
        return reasons, errors
    for k in sorted(cur["kinds"] - prev["kinds"]):
        reasons.append(f"fresh_new:{k}")
    for k, _ in COUNTS:
        if k in prev["kinds"] and cur["counts"][k] > prev["counts"][k]:
            reasons.append(f"fresh_up:{k}")
    if cur["stale_ids"] - prev["stale_ids"] and "stale" in prev["kinds"]:
        reasons.append("stale_id_new")
    if isinstance(cur["type_b"], int):
        if isinstance(prev["type_b"], int):
            if cur["type_b"] > prev["type_b"]:
                reasons.append("dup_b_up")
        elif cur["type_b"] > 0:
            reasons.append("dup_b_up")
    return reasons, errors


def run(state_dir: Path = DEFAULT_STATE, trial_fn: Callable[[Path], dict[str, Any]] | None = None
        ) -> tuple[str, int]:
    trial_fn = trial_fn or run_trial_subprocess
    prev_raw = load_prev(state_dir)  # 試運転が latest.json を上書きする前に読む
    try:
        result = trial_fn(state_dir)
    except Exception:  # noqa: BLE001  動かない＝起こす
        return "seen=0 new=1 error=trial", 0
    if result.get("status") == "skipped_disabled":
        return "seen=0 new=0 disabled=1", 1
    try:
        cur = facts(result)
    except Exception:  # noqa: BLE001
        return f"seen=0 new=1 error=shape status={result.get('status')}", 0
    try:
        prev = facts(prev_raw) if prev_raw is not None else None
    except Exception:  # noqa: BLE001
        prev = None
    reasons, errors = compare(cur, prev)
    line = f"seen={cur['csv_rows']} new={len(reasons) + len(errors)}"
    if reasons:
        line += " reasons=" + ",".join(reasons)
    if errors:
        line += " error=" + ",".join(errors)
    c = cur["counts"]
    line += (f" status={cur['status']} type_b={cur['type_b']} same_day={cur['same_day']}"
             f" link_broken={c['link_broken']} stale={c['stale']} missing={c['missing']} import={cur['import']}")
    return line, 0 if (reasons or errors) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="613 Zaim鮮度・二重取込の事前チェック")
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE, help="613 の記録の場所（既定 ~/.jarvis_state/613）")
    a = ap.parse_args(argv)
    try:
        line, code = run(a.state_dir)
    except Exception as e:  # noqa: BLE001  判定できない＝起こす
        line, code = f"seen=0 new=1 error={type(e).__name__}", 0
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
