#!/usr/bin/env python3
"""611 週次の運用口。run は Slack と sync_meta の専用キーだけへ書く。

run --dry-run は試運転と同じ読み取り・手元保存だけ。定時・頻度は変えない。
週（月曜始まり）ごとに結果を固定し、成功済みの出口は再実行しない。
Slack の送信結果が不明な時は自動再送せず、実投稿を人が照合する。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

import jarvis_resource_611_trial as trial

ENV_KEYS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY",
            "SLACK_WEBHOOK_AI_TEAM_OPS", "SLACK_WEBHOOK_AI_TEAM_CONSULT")
POSTER = trial.REPO / "scripts" / "jarvis_slack_webhook_post.py"


def load_env() -> None:
    """秘密の正本を読む。値を表示せず、設定済みの環境変数は保つ。"""
    for path in (Path.home() / "git-repos/.env.jarvis_private", trial.REPO / ".env.jarvis_private"):
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().removeprefix("export ").partition("=")
            if sep and key.strip() in ENV_KEYS and not os.environ.get(key.strip()):
                os.environ[key.strip()] = value.strip().strip('"').strip("'")
        return


def write_memo(row: dict) -> str:
    """固定の sync_meta キーへの upsert。別の表・キー・関数は呼ばない。"""
    if set(row) != {"key", "value", "updated_at"} or row["key"] != trial.MEMO_KEY:
        return "failed"
    try:
        url = os.environ["JARVIS_SUPABASE_URL"].strip().rstrip("/")
        key = os.environ["JARVIS_SUPABASE_SERVICE_ROLE_KEY"].strip()
        req = urllib.request.Request(
            f"{url}/rest/v1/sync_meta?on_conflict=key", method="POST",
            data=json.dumps(row, ensure_ascii=False).encode("utf-8"),
            headers={"apikey": key, "Authorization": f"Bearer {key}",
                     "Content-Type": "application/json",
                     "Prefer": "resolution=merge-duplicates,return=minimal"})
        with urllib.request.urlopen(req, timeout=30) as response:
            return "sent" if 200 <= response.status < 300 else "failed"
    except Exception as exc:
        # HTTP の本文・URL・秘密をログへ出さない。upsert なので再試行できる。
        print(f"611 sync_meta: {type(exc).__name__}", file=sys.stderr)
        return "failed"


def post_slack(channel: str, text: str, receipt: Path, signal: str) -> str:
    """既存の投稿口を使う。指定先未設定時の #report への代替は使わない。"""
    if channel not in ("ops", "consult") or not os.environ.get(f"SLACK_WEBHOOK_AI_TEAM_{channel.upper()}"):
        return "failed"
    try:
        proc = subprocess.run(
            [sys.executable, str(POSTER), "--channel", channel, "--agent", "611",
             "--signal", signal, "--no-fb-footer", "--text", text,
             "--receipt-file", str(receipt)], capture_output=True, text=True, timeout=90)
        result, _ = trial.load_json(receipt)
        if result and result.get("status") in ("sent", "unknown"):
            return result["status"]
        # exit 0 でも受領記録が無ければ成功とは断定しない（共通口の重複見送り等）。
        return "unknown" if proc.returncode == 0 else "failed"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def save_delivery(path: Path, delivery: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(delivery, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def operate(now, state_dir: Path, *, dry_run: bool = False, collect=None,
            memo_writer=None, poster=None) -> dict:
    collect = collect or trial.run_trial
    memo_writer = memo_writer or write_memo
    poster = poster or post_slack
    if dry_run or trial.truthy(os.environ.get("JARVIS_RESOURCE_611_DISABLE")):
        result = collect(now, dict(os.environ))
        trial.save_run(result, state_dir)
        return result

    state_dir.mkdir(parents=True, exist_ok=True)
    # 同じ週の並行実行と手動再実行を直列化。dry-run は配信台帳に触らない。
    with (state_dir / "delivery.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        week = now.strftime("%G-W%V")
        path = state_dir / f"delivery-{week}.json"
        delivery, err = trial.load_json(path)
        if err and err != "missing":
            raise RuntimeError("611 配信記録が読めないため停止（自動再送しない）")
        if delivery is not None and (
                not isinstance(delivery, dict) or delivery.get("week") != week or
                not isinstance(delivery.get("result"), dict) or
                not isinstance(delivery.get("exits"), dict) or
                not {"sync_meta", "ops"}.issubset(delivery["exits"]) or
                any(v not in ("pending", "sent", "failed", "unknown", "sending")
                    for v in delivery["exits"].values())):
            raise RuntimeError("611 配信記録の形が違うため停止（自動再送しない）")
        if delivery is None:
            result = collect(now, dict(os.environ), trigger="週次（運用）")
            if result["status"] in ("failed", "skipped_disabled"):
                trial.save_run(result, state_dir)
                return result  # 入力失敗は投稿・書込しない。修復後に取り直す。
            result["mode"] = "run"
            result["writes"] = "Slack #ops・必要時 #consult、sync_meta の resource_611_weekly_memo のみ"
            for step in result["steps"]:
                if step["step"] == "n05":
                    step["reason"] = "松野さんの判断。採否の自動保存・頻度の本番変更はしない"
            result["ops_text"] = result["ops_text"].replace("試運転・", "")
            counts = result["summary"]["proposals"]
            result["ops_text"] += f"\n\n頻度の案: 減{counts['減']}・増{counts['増']}・据置{counts['据置']}（自動変更なし）"
            if result.get("consult_text"):
                result["consult_text"] = result["consult_text"].replace("（試運転・未送信）", "")
            delivery = {"week": week, "result": result, "exits": {"sync_meta": "pending", "ops": "pending"}}
            if result.get("consult_text"):
                delivery["exits"]["consult"] = "pending"
            save_delivery(path, delivery)
        result = delivery["result"]
        exits = delivery["exits"]
        if exits["sync_meta"] != "sent":
            exits["sync_meta"] = memo_writer(result["sync_meta_row"])
            save_delivery(path, delivery)
        for channel in ("ops", "consult"):
            if channel not in exits or exits[channel] in ("sent", "unknown", "sending"):
                continue
            # プロセス中断時も送達不明として残し、自動再送を止める。
            exits[channel] = "sending"
            save_delivery(path, delivery)
            receipt = state_dir / f"receipt-{week}-{channel}.json"
            signal = "yellow" if result["status"] == "partial" or result["summary"]["tight"] or channel == "consult" else "green"
            exits[channel] = poster(channel, result[f"{channel}_text"], receipt, signal)
            save_delivery(path, delivery)
        delivery["status"] = "ok" if all(v == "sent" for v in exits.values()) else "failed"
        save_delivery(path, delivery)
        result["delivery"] = {"week": week, "status": delivery["status"], "exits": dict(exits)}
        for step in result["steps"]:
            if step["step"] == "n06":
                step.update(note="sync_meta への書込", delivery=exits["sync_meta"])
            elif step["step"] == "n07":
                step.update(note="週次 Slack 投稿", sent=exits["ops"] == "sent",
                            delivery={k: v for k, v in exits.items() if k != "sync_meta"})
        trial.save_run(result, state_dir)
        return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="週次の運用（Slack と週のメモ）")
    run.add_argument("--dry-run", action="store_true", help="送信・DB書込なし")
    run.add_argument("--state-dir", type=Path, default=trial.DEFAULT_STATE)
    args = parser.parse_args(argv)
    load_env()
    try:
        result = operate(trial.now_jst(), args.state_dir, dry_run=args.dry_run)
    except (OSError, RuntimeError) as exc:
        print(f"611 運用停止: {type(exc).__name__}（配信記録を確認）", file=sys.stderr)
        return 1
    print(trial.format_summary(result))
    if result.get("delivery"):
        print(json.dumps(result["delivery"], ensure_ascii=False))
    return 0 if result["status"] != "failed" and result.get("delivery", {}).get("status") != "failed" else 1


if __name__ == "__main__":
    sys.exit(main())
