#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""会話駆動ステータス提案（Phase 5）— 提案→了承→適用。

何をする物か:
  発言の文から合図を読み、Todoist のタスクの動かし方を提案する。AI は呼ばない（決まった言い回しの照合だけ）。
    「完了しました」等（相手の完了） → 未着手・進行中・相手待ちのタスクを「オーナー確認」へ移す提案
    「全部終わりでいいよ」等（一括）  → 「オーナー確認」列のタスクを complete する提案
  実際に動かすのは、本人が番号で了承した分（--apply --select）だけ。無言の自動 close・対外通知はしない。

入力:
  --text '…' ／ --from-file パス ／ 標準入力   発言の文（どれか1つ。--from-file が --text より優先）
                         --apply の時は無くてよい（付けると、保存した提案の文と同じかを確かめる）
  --lane ID              1レーンに絞る（省略時は DEFAULT_LANES を横断）
  --apply --select 1,3   保存した提案の、了承した番号だけ適用（Todoist に書き込む）
  --dry-run              提案だけ（既定と同じ）。--apply と一緒なら、適用する対象を出すだけで書き込まない
  --json                 提案を JSON でも出す（提案の時だけ）
  合図の言い回しは config/todoist_extract_signals.yaml の status_signals。
  タスクは子スクリプト jarvis_todoist_api.py lane の出力（読むだけ）。

出力:
  stdout に番号つきの提案と適用の結果。状態は .jarvis_state/todoist_conv_status.json（リポ基準・git 対象外）。
  状態ファイルは提案の時に毎回書く（--dry-run でも。最後の提案・時刻・発言の文の先頭500字）。
  終了コード: 0=終了／1=適用に1件でも失敗あり／
              2=書き込む前に止めた（発言の文・--select・保存した提案が無い、提案が古い、番号や文が合わない）。

注意:
  - --apply は提案を作り直さない。直前に保存した提案の番号を、その task_id に当てる。
    提案をやり直すと番号も変わるので、了承は最後に出した提案の番号でもらう。
  - 提案から MAX_AGE_HOURS 時間を過ぎたら適用しない。提案からやり直す。
  - 番号に1つでも間違いがあれば、何も書き込まずに止まる。
  - 適用に失敗した分は「失敗」と出し、残りは続ける。成功した分は控えるので、同じ番号でやり直しても
    二重に適用しない（失敗した分だけやり直す。コメントは重なることがある）。
  - 文の中の相手の名前では絞らない。候補が多い時は --lane で絞る。

設定（秘密の値はコード・ログに出さない。雛形は config/personal.example.env）:
  JARVIS_PYTHON_MAC   子スクリプトを動かす Python（任意）。環境変数 → .env.jarvis_private の順に読む。
                      無ければホーム直下 selenium_env/venv/bin/python、それも無ければ起動した Python
  Todoist のトークンはこのスクリプトでは読まない。子の jarvis_todoist_api.py が環境変数から読むので、
  .env.jarvis_private を source するか、1Password の op run で入れて実行する。

画面:
  ブラウザ・Selenium は使わない（selenium_env は Python の置き場の名前だけ）。画面なし・ロック中でも動く。

実行例:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_conv_status_propose.py \\
    --text '管理会社から対応完了の連絡がありました'
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_conv_status_propose.py \\
    --text '全部終わりでいいよ' --lane apps --dry-run
  # 了承後
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_conv_status_propose.py \\
    --apply --select 1

テスト: scripts/tests/test_jarvis_todoist_conv_status_propose.py（子プロセス・ネットワークなし）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
SIGNALS = REPO / "config" / "todoist_extract_signals.yaml"
STATE = REPO / ".jarvis_state" / "todoist_conv_status.json"
DEFAULT_PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"
API = REPO / "scripts" / "jarvis_todoist_api.py"
JST = timezone(timedelta(hours=9))
# 保存した提案を適用してよい時間
MAX_AGE_HOURS = 24
# --lane を省いた時に見るレーン（ID の定義は config/todoist_projects.yaml）
DEFAULT_LANES = ["properties", "apps", "ai_raimo", "kamiooya", "kanji", "kodate", "kazoku"]


def _setting(key: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む（jarvis_personal_config と同じ読み方）。値は出さない。"""
    try:
        from jarvis_personal_config import personal_value  # noqa: PLC0415

        return (personal_value(key) or "").strip()
    except Exception:  # noqa: BLE001 — 読めない時は環境変数だけ
        return (os.environ.get(key) or "").strip()


def _py() -> str:
    """子スクリプトの Python。設定 JARVIS_PYTHON_MAC → ホーム直下の既定 → 起動した Python の順。"""
    v = _setting("JARVIS_PYTHON_MAC")
    py = Path(v).expanduser() if v else DEFAULT_PY
    return str(py) if py.is_file() else sys.executable


def _now() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def _load_yaml() -> dict[str, Any]:
    import yaml  # type: ignore

    return yaml.safe_load(SIGNALS.read_text(encoding="utf-8")) or {}


def _load_state() -> dict[str, Any]:
    empty: dict[str, Any] = {"last_proposals": [], "applied": []}
    if not STATE.is_file():
        return empty
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
    except ValueError:
        data = None
    if not isinstance(data, dict):
        print("⚠ 状態ファイルが読めないため、保存なしとして扱います", file=sys.stderr)
        return empty
    return data


def _save_state(data: dict[str, Any]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _match_kind(text: str, signals: dict[str, Any]) -> str | None:
    st = signals.get("status_signals") or {}
    for pat in st.get("bulk_close") or []:
        if pat and pat in text:
            return "bulk_close"
    for pat in st.get("partner_done") or []:
        if pat and pat in text:
            return "partner_done"
    # soft variants
    if re.search(r"全部.*(終わ|完了)", text):
        return "bulk_close"
    if re.search(r"(対応)?完了(しました|いたしました)?|終わりました", text):
        return "partner_done"
    return None


def _lane_open_tasks(lane: str) -> list[dict[str, str]]:
    """Parse `lane` CLI output for open tasks (non-HOLD optional filter later)."""
    r = subprocess.run(
        [_py(), str(API), "lane", "--id", lane],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=60,
    )
    if r.returncode != 0:
        print(r.stderr or r.stdout, file=sys.stderr)
        return []
    out: list[dict[str, str]] = []
    for line in (r.stdout or "").splitlines():
        m = re.match(r"\s*\[([^\]]+)\]\s+(\S+)\s+(.+)$", line)
        if not m:
            continue
        status, tid, title = m.group(1), m.group(2), m.group(3).strip()
        if status in ("完了",):
            continue
        out.append({"status": status, "task_id": tid, "title": title, "lane": lane})
    return out


def _propose(text: str, lane: str | None) -> list[dict[str, Any]]:
    signals = _load_yaml()
    kind = _match_kind(text, signals)
    if not kind:
        print("📎 会話駆動ステータス: 該当シグナルなし（完了／一括クローズの言い回しが必要）")
        return []

    lanes = [lane] if lane else DEFAULT_LANES
    proposals: list[dict[str, Any]] = []

    if kind == "partner_done":
        for ln in lanes:
            for t in _lane_open_tasks(ln):
                if t["status"] in ("オーナー確認", "HOLD"):
                    continue
                # 進行中／相手待ち／未着手を完了候補へ
                proposals.append(
                    {
                        "kind": "owner_confirm",
                        "lane": t["lane"],
                        "task_id": t["task_id"],
                        "title": t["title"],
                        "from_status": t["status"],
                        "reason": "相手完了シグナル → オーナー確認へ",
                    }
                )
    else:  # bulk_close
        for ln in lanes:
            for t in _lane_open_tasks(ln):
                if t["status"] != "オーナー確認":
                    continue
                proposals.append(
                    {
                        "kind": "complete",
                        "lane": t["lane"],
                        "task_id": t["task_id"],
                        "title": t["title"],
                        "from_status": t["status"],
                        "reason": "一括クローズ了承候補（オーナー確認列のみ）",
                    }
                )

    print("📎 会話駆動ステータス（提案）")
    if not proposals:
        print("- 候補なし（対象タスク無し／既にオーナー確認のみ等）")
        return []
    for i, p in enumerate(proposals, 1):
        print(
            f"- [{i}] {p['kind']} | {p['lane']} | {p['task_id']} | "
            f"{p['from_status']} → {p['title'][:60]}"
        )
        print(f"    理由: {p['reason']}")
    print(f"了承なら `--apply --select N`（カンマ区切り可・{MAX_AGE_HOURS}時間以内）。即 close しない（owner_confirm は二段）。")
    return proposals


def _check_saved(st: dict[str, Any], text: str, lane: str | None) -> str:
    """保存した提案を適用してよいか。だめなら理由を返す（よければ空文字）。"""
    proposals = st.get("last_proposals") or []
    if not proposals:
        return "保存した提案がありません"
    try:
        age = datetime.now(JST) - datetime.fromisoformat(str(st.get("last_at") or ""))
    except (ValueError, TypeError):
        return "保存した提案の時刻が読めません"
    if not timedelta(0) <= age <= timedelta(hours=MAX_AGE_HOURS):
        return f"保存した提案が古いか、時刻が合いません（{st['last_at']}・期限{MAX_AGE_HOURS}時間）"
    if text and text[:500] != st.get("last_text"):
        return "発言の文が、保存した提案の文と違います"
    if lane and any(p["lane"] != lane for p in proposals):
        return f"保存した提案に {lane} 以外のレーンが入っています"
    return ""


def _parse_select(raw: str, count: int) -> list[int] | None:
    """1,2,3 → [1, 2, 3]（重複は1つに）。数字でない・範囲外が1つでもあれば None。"""
    parts = [x.strip() for x in raw.split(",") if x.strip()]
    if not parts or any(not x.isdecimal() or not 1 <= int(x) <= count for x in parts):
        return None
    return list(dict.fromkeys(int(x) for x in parts))


def _run_api(*args: str) -> bool:
    """子スクリプトを動かし、成功したかを返す。失敗の中身は子の stderr に出る。"""
    return subprocess.run([_py(), str(API), *args], cwd=str(REPO), check=False).returncode == 0


def _apply_one(p: dict[str, Any]) -> str:
    """1件を適用する。失敗したら理由を返す（成功は空文字）。"""
    if p["kind"] == "owner_confirm":
        if not _run_api(
            "update-status", "--task-id", p["task_id"], "--lane", p["lane"], "--status", "オーナー確認"
        ):
            return "オーナー確認へ移せなかった"
        if not _run_api(
            "comment",
            "--task-id",
            p["task_id"],
            "--text",
            (
                "サマリ: 会話駆動でオーナー確認へ（相手完了シグナル）。了承後に完了して。\n"
                f"アウトプット:\n- 出典テキスト反映（conv_status {_now()}）"
            ),
        ):
            return "移動は済み・コメントを付けられなかった"
        return ""
    if p["kind"] == "complete":
        if not _run_api(
            "complete-task",
            "--lane",
            p["lane"],
            "--task-id",
            p["task_id"],
            "--comment",
            (
                "タスク完了したよ（Jarvis・一括クローズ了承）\n"
                "サマリ: 会話駆動の一括完了。\n"
                "アウトプット:\n- conv_status_propose"
            ),
        ):
            return "完了にできなかった"
        return ""
    return f"知らない種類: {p['kind']}"


def _apply_saved(raw_select: str, text: str, lane: str | None, *, dry_run: bool) -> int:
    """保存した提案の番号を適用する。提案は作り直さない。"""
    st = _load_state()
    reason = _check_saved(st, text, lane)
    if reason:
        print(f"ERROR: {reason}。適用せずに止めました。先に提案をやり直してください", file=sys.stderr)
        return 2
    proposals = st["last_proposals"]
    select = _parse_select(raw_select, len(proposals))
    if select is None:
        print(f"ERROR: --select は 1〜{len(proposals)} の番号で指定してください。適用せずに止めました", file=sys.stderr)
        return 2

    print(f"📎 会話駆動ステータス（適用・提案 {st['last_at']}）")
    ok = failed = 0
    for i in select:
        p = proposals[i - 1]
        name = f"[{i}] {p['kind']} | {p['lane']} | {p['task_id']} | {p['title'][:60]}"
        if p.get("applied_at"):
            print(f"- 適用済みのため飛ばす: {name}")
            continue
        if dry_run:
            print(f"- 対象（書き込まない）: {name}")
            continue
        why = _apply_one(p)
        if why:
            failed += 1
            print(f"- ❌ 失敗: {name}（{why}）")
            continue
        ok += 1
        print(f"- 適用: {name}")
        # 途中で止まっても二重に適用しないよう、1件ごとに控える
        p["applied_at"] = _now()
        _save_state(st)
    if dry_run:
        return 0
    st.setdefault("applied", []).append({"at": _now(), "n": ok, "failed": failed, "select": select})
    _save_state(st)
    print(f"applied={ok} 失敗={failed}")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="会話駆動ステータス提案")
    ap.add_argument("--text", default="", help="相手／自分の発言テキスト")
    ap.add_argument("--from-file", type=Path, help="テキストファイル")
    ap.add_argument("--lane", default="", help="絞り込みレーン（省略時は主要レーン横断）")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--select", default="", help="1,2,3")
    ap.add_argument("--dry-run", action="store_true", help="書き込まない（--apply と一緒なら対象を出すだけ）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    text = (args.text or "").strip()
    if args.from_file:
        text = args.from_file.read_text(encoding="utf-8").strip()
    lane = args.lane.strip() or None
    if args.apply:
        if not args.select.strip():
            print("ERROR: --apply には --select が必要", file=sys.stderr)
            return 2
        return _apply_saved(args.select, text, lane, dry_run=args.dry_run)

    if not text and not sys.stdin.isatty():
        text = sys.stdin.read().strip()
    if not text:
        print("ERROR: --text / --from-file / stdin が必要", file=sys.stderr)
        return 2

    proposals = _propose(text, lane)
    st = _load_state()
    st["last_proposals"] = proposals
    st["last_text"] = text[:500]
    st["last_at"] = _now()
    _save_state(st)

    if args.json:
        print(json.dumps({"proposals": proposals}, ensure_ascii=False))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
