#!/usr/bin/env python3
"""KURASHIFT: アプリのボタンで積まれたジョブ（kurashift_jobs）を Mac で実行する。

目的
----
アプリのボタンが kurashift_jobs に status=queued の行を入れる。この worker が
それを取り（queued→running の CAS）、許可済みの job_type だけを決まった
scripts/*.py の子プロセスとして実行し、結果・ログを同じ行へ書き戻す。
許可リストは config/trade_theme_playbook.yaml の allowed_jobs。

前提
----
  - Python に pyyaml / supabase（selenium_env の venv に入っている）
  - Supabase の URL・キーは環境変数（値はリポに置かない）。常駐時は
    launchd/kurashift_job_worker_runner.sh が <repo>/.env.jarvis_private を読む
  - 子スクリプトごとの前提（Gmail・ブラウザ等）はそれぞれの先頭を見る

設定（環境変数。未設定・空なら右の既定値＝従来どおり。見本:
config/kurashift_job_worker.example.env）:
  JARVIS_SUPABASE_URL（または NEXT_PUBLIC_SUPABASE_URL）  必須
  JARVIS_SUPABASE_SERVICE_ROLE_KEY                        必須（秘密）
  KURASHIFT_PYTHON          子プロセスに使う Python
                            既定 ~/selenium_env/venv/bin/python（無ければ今の Python）
  KURASHIFT_PLAYBOOK        許可リスト YAML（既定 <repo>/config/trade_theme_playbook.yaml）
  KURASHIFT_FORM_FILL_MODE  re_ops_form_fill のブラウザの出し方
                            headed  （既定）画面にブラウザを出し、入力後も開いたまま残す。
                                     本人が画面で確かめて送る運用。ログイン中の画面が要る
                            headless 画面を出さずに入力・保存して閉じる（確認は保存結果で）

起動
----
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  PY=${KURASHIFT_PYTHON:-python3}
  $PY scripts/jarvis_kurashift_job_worker.py --dry-run   # 取らずに実行予定のコマンドだけ表示
  $PY scripts/jarvis_kurashift_job_worker.py --once      # 1件だけ実行
  $PY scripts/jarvis_kurashift_job_worker.py             # 最大 --limit 件
  常駐は jarvis_kurashift_job_watch.py（launchd/install_kurashift_job_worker_launchd.sh）
  から呼ばれる。

失敗時
------
  - 「JARVIS_SUPABASE_URL / ... required」: .env.jarvis_private を読み込んでいない
  - 行が failed・error_text="job_type not allowed": playbook の allowed_jobs に無い
  - 行が failed・error_text="stale_running_reaped": running のまま
    --reap-stale-minutes（既定30分）を超えた。子のログ（log_text）を見る
  - 問合せ送信（re_deal_inquiry_send）は全停止中なら queued のまま残る（send_stopped）
  - 子が失敗すると error_text に残す。順は KURASHIFT_RESULT の error →
    警告（FutureWarning 等）を除いた stderr →「exit N」（アイテム813）。秘密の書込み
    （secrets_upsert）は payload を空にし、ログと error_text から値を伏せる

画面なし（headless）について（2026-12-21 試行）:
  worker 本体は画面を使わない。画面に頼るのは re_ops_form_fill（Playwright の
  Chromium を --headed --leave-open で開く）だけ。KURASHIFT_FORM_FILL_MODE=headless
  で --headed / --leave-open を付けずに起動し、通常のジョブと同じく終了を待つ。
  既定は本人が画面で確かめる運用のため headed のまま。
  Selenium は worker では使わない（venv の名前が selenium_env なだけ）。

テスト: python -m unittest discover -s scripts/tests -p 'test_jarvis_kurashift_job_worker.py'
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]
DEFAULT_PLAYBOOK = REPO / "config" / "trade_theme_playbook.yaml"
DEFAULT_PY = "~/selenium_env/venv/bin/python"
FORM_FILL_MODES = ("headed", "headless")


def env_path(name: str, default: str | Path, env: dict[str, str] | None = None) -> Path:
    """環境変数（空は未設定扱い）→ 既定値。~ を展開する。"""
    env = os.environ if env is None else env
    raw = (env.get(name) or "").strip()
    return Path(raw or str(default)).expanduser()


def resolve_python(env: dict[str, str] | None = None) -> str:
    py = env_path("KURASHIFT_PYTHON", DEFAULT_PY, env)
    return str(py if py.exists() else Path(sys.executable))


def playbook_path(env: dict[str, str] | None = None) -> Path:
    return env_path("KURASHIFT_PLAYBOOK", DEFAULT_PLAYBOOK, env)


def form_fill_mode(env: dict[str, str] | None = None) -> str:
    """re_ops_form_fill の出し方。未知の値は安全側（従来の headed）に倒す。"""
    env = os.environ if env is None else env
    raw = (env.get("KURASHIFT_FORM_FILL_MODE") or "").strip().lower()
    return raw if raw in FORM_FILL_MODES else "headed"


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


_WARNING_LINE = re.compile(r"^\S.*:\d+: [A-Za-z_]*Warning: ")


def strip_warning_lines(stderr: str) -> str:
    """stderr から Python の警告（「…:行: XxxWarning: …」と続く字下げ行）を除く（アイテム813）。"""
    out: list[str] = []
    in_warning = False
    for line in (stderr or "").splitlines():
        if _WARNING_LINE.match(line):
            in_warning = True
            continue
        if in_warning and line[:1] in (" ", "\t"):
            continue
        in_warning = False
        out.append(line)
    return "\n".join(out).strip()


def job_error_text(stdout: str, stderr: str, returncode: int, limit: int) -> str:
    """失敗した子の error_text。KURASHIFT_RESULT の error を先に、無ければ警告を除いた stderr、空なら exit N。

    子は本当のエラーを stdout の KURASHIFT_RESULT に書き、stderr には警告だけが出ることがある。
    stderr をそのまま入れると error_text が警告だけで埋まる（アイテム813）。
    """
    err = ""
    for line in reversed((stdout or "").splitlines()):
        if not line.startswith("KURASHIFT_RESULT:"):
            continue
        try:
            parsed = json.loads(line[len("KURASHIFT_RESULT:") :])
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and parsed.get("error"):
            err = str(parsed.get("error"))
        break
    if not err:
        err = strip_warning_lines(stderr)
    if not err:
        err = f"exit {returncode}"
    return err[:limit]


def merge_result_preserving_ack(
    sb: Any, job_id: str, new_result: dict[str, Any], payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """result を差し替えるとき user_acked_at を残し、deal_id を result にも載せる。"""
    out = dict(new_result)
    try:
        prev = (
            sb.table("kurashift_jobs")
            .select("result")
            .eq("id", job_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        old = (prev[0].get("result") if prev else None) or {}
        if isinstance(old, dict) and old.get("user_acked_at"):
            out["user_acked_at"] = old["user_acked_at"]
            if old.get("user_acked_by"):
                out["user_acked_by"] = old["user_acked_by"]
    except Exception:  # noqa: BLE001
        pass
    if payload and isinstance(payload, dict):
        did = payload.get("deal_id")
        if did and "deal_id" not in out:
            out["deal_id"] = did
    return out


def load_allowed() -> set[str]:
    data = yaml.safe_load(playbook_path().read_text(encoding="utf-8")) or {}
    return set(data.get("allowed_jobs") or [])


def sb_client() -> Any:
    from supabase import create_client

    url = os.environ.get("JARVIS_SUPABASE_URL") or os.environ.get("NEXT_PUBLIC_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY required")
    return create_client(url, key)


def command_for(job_type: str, payload: dict[str, Any]) -> list[str]:
    py = resolve_python()
    year = str(payload.get("fiscal_year") or datetime.now().year)
    scope = str(payload.get("scope") or "personal")
    asset_args = []
    if job_type == 'portfolio_weekly':
        from jarvis_asset_618_runtime import ident
        import uuid
        retry = payload.get('retry_run')
        only = payload.get('target_ids')
        if retry and (only or payload.get('force')):
            raise ValueError('ambiguous_asset_retry_scope')
        if retry:
            if str(uuid.UUID(str(retry))) != retry:
                raise ValueError('invalid_asset_retry_id')
            asset_args += ['--retry-run', retry]
        if only is not None:
            if not isinstance(only, list) or not only:
                raise ValueError('invalid_asset_targets')
            asset_args += ['--only', ','.join(ident(x) for x in only)]
    mapping = {
        "lifeplan_ingest_actuals": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_lifeplan.py"),
            "--step",
            "ingest_actuals",
            "--year",
            year,
        ],
        "lifeplan_revise_budget": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_lifeplan.py"),
            "--step",
            "revise_budget",
            "--year",
            year,
        ],
        "lifeplan_update_century": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_lifeplan.py"),
            "--step",
            "update_century",
            "--year",
            year,
        ],
        "lifeplan_push_zaim": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_lifeplan.py"),
            "--step",
            "push_zaim",
            "--year",
            year,
            # 試し（dry_run）を優先し、その時は本番反映の印を渡さない
            *(
                ["--dry-run"]
                if payload.get("dry_run")
                else ["--confirm-apply"] if payload.get("confirm_apply") else []
            ),
        ],
        "lifeplan_snapshot": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_lifeplan.py"),
            "--step",
            "snapshot",
            "--year",
            year,
        ],
        "tax_build_yayoi_csv": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_tax.py"),
            "--build-csv",
            "--year",
            year,
        ],
        "tax_ingest_accountant_mail": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_tax.py"),
            "--ingest-mail",
            "--year",
            year,
            "--scope",
            scope,
        ],
        "tax_ingest_manual_dir": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_tax.py"),
            "--ingest-manual-dir",
            "--year",
            year,
        ],
        "tax_export_evidence": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_tax.py"),
            "--export-evidence",
            "--year",
            year,
            "--evidence-id",
            str(payload.get("evidence_id") or ""),
        ],
        "portfolio_weekly": [
            py,
            str(REPO / "scripts" / "jarvis_portfolio_weekly.py"),
            *asset_args,
            # Mac worker 本線はフル収集（クラウドは GHA trade-desk-weekly）。手動ボタンは force 可。
            *(["--force"] if payload.get("force") else []),
            *(["--cloud-only"] if payload.get("cloud_only") else []),
        ],
        "theme_preview": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_theme.py"),
            "--preview",
            "--theme-id",
            str(payload.get("theme_id") or ""),
        ],
        "theme_propose_from_status": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_theme.py"),
            "--propose-from-status",
            "--limit",
            str(payload.get("limit") or 6),
            *(["--include-index-rb"] if payload.get("include_index_rb") else []),
        ],
        "theme_ensure_index_rb": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_theme.py"),
            "--ensure-index-rb",
        ],
        "theme_execute_assist": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_theme.py"),
            "--execute-assist",
            "--theme-id",
            str(payload.get("theme_id") or ""),
        ],
        # 発注前プレビューのみ。確定（対外確認ゲート）はオーナーが CLI で実行する
        "stock_order_preview": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_stock_order.py"),
            "--preview",
            "--symbol",
            str(payload.get("symbol") or ""),
        ],
        "secrets_status": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_secrets.py"),
            "--status",
        ],
        "buy_plan_ingest": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_buy_plan_ingest.py"),
            *(["--canonical-only"] if payload.get("canonical_only") else []),
        ],
        "buy_plan_export": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_buy_plan_export.py"),
        ],
        "re_mail_match": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_property_mail_match.py"),
            *(["--apply"] if payload.get("apply", True) else ["--dry-run"]),
            "--days",
            str(payload.get("days") or 120),
            "--limit",
            str(payload.get("limit") or 40),
        ],
        "re_deal_mark_gmail_read": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_property_mail_match.py"),
            "--mark-read-deal-id",
            str(payload.get("deal_id") or ""),
            *(["--dry-run"] if payload.get("dry_run") else []),
        ],
        "re_deal_inquiry_send": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_re_inquiry.py"),
            "--send-deal-id",
            str(payload.get("deal_id") or ""),
            *(["--to", str(payload.get("to"))] if payload.get("to") else []),
            *(["--subject", str(payload.get("subject"))] if payload.get("subject") else []),
            *(["--body", str(payload.get("body"))] if payload.get("body") else []),
            *(["--handoff"] if payload.get("handoff") else []),
            *(
                ["--inquiry-channel", str(payload.get("inquiry_channel"))]
                if payload.get("inquiry_channel")
                else []
            ),
            "--i-confirm-send",
        ],
        "re_deal_inquiry_poll": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_re_inquiry.py"),
            "--poll-replies",
            *(["--deal-id", str(payload.get("deal_id"))] if payload.get("deal_id") else []),
            *(["--dry-run"] if payload.get("dry_run") else []),
        ],
        "re_deal_ops_pack": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_re_inquiry.py"),
            "--build-ops-pack",
            "--deal-id",
            str(payload.get("deal_id") or ""),
        ],
        "re_deal_advice": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_deal_advice.py"),
            *(["--apply"] if payload.get("apply", True) else ["--dry-run"]),
        ],
        "ops_consult_ingest": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_ops_consult_ingest.py"),
        ],
        "ops_consult_answer": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_ops_consult_answer.py"),
            "--deal-id",
            str(payload.get("deal_id") or ""),
            "--summary",
            str(payload.get("summary") or ""),
            *(
                ["--verdict", str(payload.get("verdict"))]
                if payload.get("verdict")
                else []
            ),
            *(
                ["--comment", str(payload.get("comment"))]
                if payload.get("comment")
                else []
            ),
            *(["--seed-awaiting"] if payload.get("seed_awaiting") else []),
            *(["--apply"] if payload.get("apply", True) else ["--dry-run"]),
        ],
        "re_sync_loan_tracker": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_loan_tracker_sync.py"),
            *(["--dry-run"] if payload.get("dry_run") else []),
        ],
        "re_revise_plan": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_re_revise_plan.py"),
            "--year",
            year,
            *(
                ["--apply"]
                if payload.get("apply") or payload.get("confirm_apply")
                else ["--dry-run"]
            ),
            *(
                ["--note", str(payload.get("note"))]
                if payload.get("note")
                else []
            ),
        ],
        "re_vendor_sync": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_vendor_sync.py"),
            "--apply",
        ],
        "re_vendor_stall_check": [
            py,
            str(REPO / "scripts" / "jarvis_vendor_outreach_stall_runner.py"),
            "--apply",
            "--lane",
            str(payload.get("lane") or "all"),
            *(
                ["--force-refill"]
                if payload.get("force_refill")
                else []
            ),
            *(
                ["--daily-report"]
                if payload.get("daily_report")
                else []
            ),
        ],
        "re_vendor_judgment": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_re_vendor_judgment.py"),
            "--vendor-id",
            str(payload.get("vendor_id") or ""),
            "--note",
            str(payload.get("note") or ""),
            *(
                ["--judgment", str(payload.get("judgment"))]
                if payload.get("judgment")
                else []
            ),
        ],
        "re_mgmt_vendor_sync": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_mgmt_vendor_sync.py"),
            "--apply",
        ],
        "re_mgmt_vendor_decision": [
            py,
            str(REPO / "scripts" / "jarvis_s9_decision_apply.py"),
            "--payload-json",
            json.dumps(payload, ensure_ascii=False),
        ],
        "re_repair_vendor_sync": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_repair_vendor_sync.py"),
            "--apply",
        ],
        "re_ops_form_draft": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_re_ops_form_draft.py"),
            "--deal-id",
            str(payload.get("deal_id") or ""),
            "--apply",
        ],
        "re_ops_form_fill": [
            py,
            str(REPO / "scripts" / "jarvis_kurashift_re_ops_form_fill.py"),
            "--deal-id",
            str(payload.get("deal_id") or ""),
            "--apply",
            *(["--headed", "--leave-open"] if form_fill_mode() == "headed" else []),
        ],
    }
    cmd = mapping.get(job_type)
    if not cmd:
        raise ValueError(f"unsupported job_type: {job_type}")
    return cmd


def run_secrets_upsert(sb: Any, row: dict[str, Any], *, dry_run: bool) -> str:
    """秘密を一時ファイル経由で書き込み、成功後にジョブ payload を空にする。"""
    job_id = row["id"]
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    updates = payload.get("updates") if isinstance(payload.get("updates"), dict) else {}
    print(f"# job {job_id} type=secrets_upsert keys={sorted(updates.keys())}")
    if dry_run:
        print("  dry-run: secrets upsert", sorted(updates.keys()))
        return "dry_run"

    # claim_job 済み想定（status=running）

    py = resolve_python()
    tmp = Path(tempfile.mkstemp(prefix="kurashift_secrets_", suffix=".json")[1])
    try:
        tmp.write_text(json.dumps(updates, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        proc = subprocess.run(
            [
                py,
                str(REPO / "scripts" / "jarvis_kurashift_secrets.py"),
                "--upsert-file",
                str(tmp),
            ],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=60,
            env=os.environ.copy(),
        )
        log = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        # 値をログから落とす（念のため）
        def _scrub(text: str) -> str:
            for v in updates.values():
                if v and str(v) in text:
                    text = text.replace(str(v), "***")
            return text

        log = _scrub(log)
        ok = proc.returncode == 0
        result: dict[str, Any] = {"returncode": proc.returncode, "keys": sorted(updates.keys())}
        for line in (proc.stdout or "").splitlines():
            if line.startswith("KURASHIFT_RESULT:"):
                try:
                    parsed = json.loads(line[len("KURASHIFT_RESULT:") :])
                    result["parsed"] = {
                        "updated": parsed.get("updated"),
                        "added": parsed.get("added"),
                        "rejected": parsed.get("rejected"),
                        "set_count": parsed.get("set_count"),
                    }
                except json.JSONDecodeError:
                    pass
        result = merge_result_preserving_ack(sb, job_id, result, None)
        sb.table("kurashift_jobs").update(
            {
                "status": "succeeded" if ok else "failed",
                "payload": {},  # 秘密を残さない
                "log_text": log[-20000:],
                "result": result,
                "error_text": None if ok else _scrub(job_error_text(proc.stdout or "", proc.stderr or "", proc.returncode, 2000)),
                "finished_at": now_iso(),
            }
        ).eq("id", job_id).execute()
        return "ok" if ok else "fail"
    except Exception as e:  # noqa: BLE001
        sb.table("kurashift_jobs").update(
            {
                "status": "failed",
                "payload": {},
                "error_text": str(e)[:2000],
                "finished_at": now_iso(),
            }
        ).eq("id", job_id).execute()
        return "fail"
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def claim_job(sb: Any, job_id: str) -> bool:
    """queued → running の CAS。他プロセスが先に取ったら False。"""
    started = datetime.now(timezone.utc).isoformat()
    resp = (
        sb.table("kurashift_jobs")
        .update({"status": "running", "started_at": started, "error_text": None})
        .eq("id", job_id)
        .eq("status", "queued")
        .execute()
    )
    if resp.data:
        return True
    # Prefer 無しで data 空の環境向けフォールバック
    cur = (
        sb.table("kurashift_jobs")
        .select("status, started_at")
        .eq("id", job_id)
        .limit(1)
        .execute()
    )
    rows = cur.data or []
    if not rows or rows[0].get("status") != "running":
        return False
    # 同時更新の曖昧時はスキップ（at-most-once）
    return False


def reap_stale_running(sb: Any, *, minutes: int = 30) -> int:
    """開始から minutes 超の running を failed にする。"""
    from datetime import timedelta

    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    resp = (
        sb.table("kurashift_jobs")
        .update(
            {
                "status": "failed",
                "error_text": "stale_running_reaped",
                "finished_at": now_iso(),
            }
        )
        .eq("status", "running")
        .lt("started_at", cutoff)
        .execute()
    )
    return len(resp.data or [])


INQUIRY_SEND_JOB = "re_deal_inquiry_send"


def inquiry_send_stopped() -> str:
    """全停止中なら理由。問合せ送信ジョブは claim せず queued のまま残す。"""
    sys.path.insert(0, str(REPO / "scripts"))
    from jarvis_kurashift_re_inquiry_rules import inquiry_send_stop_reason

    return inquiry_send_stop_reason()


def run_one(sb: Any, row: dict[str, Any], *, dry_run: bool) -> str:
    job_id = row["id"]
    job_type = row["job_type"]
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    if job_type == INQUIRY_SEND_JOB:
        stop = inquiry_send_stopped()
        if stop:
            print(f"# job {job_id} type={job_type} held (send_stopped: {stop})")
            return "send_stopped"
    allowed = load_allowed()
    if job_type not in allowed:
        err = f"job_type not allowed: {job_type}"
        if not dry_run:
            sb.table("kurashift_jobs").update(
                {
                    "status": "failed",
                    "error_text": err,
                    "finished_at": now_iso(),
                }
            ).eq("id", job_id).execute()
        return "denied"

    if job_type == "secrets_upsert":
        if dry_run:
            print("  dry-run: secrets_upsert")
            return "dry_run"
        if not claim_job(sb, job_id):
            print(f"# job {job_id} skipped (not claimed)")
            return "skipped"
        return run_secrets_upsert(sb, row, dry_run=dry_run)

    print(f"# job {job_id} type={job_type}")
    if dry_run:
        print("  dry-run:", " ".join(command_for(job_type, payload)))
        return "dry_run"

    if not claim_job(sb, job_id):
        print(f"# job {job_id} skipped (not claimed)")
        return "skipped"

    cmd = command_for(job_type, payload)
    leave_open_job = job_type == "re_ops_form_fill" and "--leave-open" in cmd
    try:
        if leave_open_job:
            # ブラウザ常駐: RESULT 行を読んだらジョブ成功にし、子プロセスは切り離す
            proc = subprocess.Popen(
                cmd,
                cwd=str(REPO),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
                env={**os.environ, "KURASHIFT_JOB_ID": str(job_id)},
            )
            log_lines: list[str] = []
            parsed: dict[str, Any] | None = None
            deadline = time.time() + int(payload.get("timeout_sec") or 300)
            assert proc.stdout is not None
            while time.time() < deadline:
                line = proc.stdout.readline()
                if not line and proc.poll() is not None:
                    break
                if not line:
                    time.sleep(0.2)
                    continue
                log_lines.append(line.rstrip("\n"))
                print(line.rstrip("\n"), flush=True)
                if line.startswith("KURASHIFT_RESULT:"):
                    try:
                        parsed = json.loads(line[len("KURASHIFT_RESULT:") :])
                    except json.JSONDecodeError:
                        parsed = None
                    break
            log = "\n".join(log_lines)
            ok = parsed is not None and int((parsed or {}).get("filled_count") or 0) > 0
            if parsed is None and proc.poll() is not None:
                ok = proc.returncode == 0
            result = {
                "returncode": 0 if ok else (proc.returncode or 1),
                "cmd": cmd,
                "leave_open": True,
                "pid": proc.pid,
            }
            if parsed:
                result["parsed"] = parsed
            result = merge_result_preserving_ack(sb, job_id, result, payload)
            sb.table("kurashift_jobs").update(
                {
                    "status": "succeeded" if ok else "failed",
                    "log_text": log[-50000:],
                    "result": result,
                    "error_text": None
                    if ok
                    else (log[-2000:] or "no KURASHIFT_RESULT")[:4000],
                    "artifacts": (result.get("parsed") or {}).get("artifacts") or [],
                    "finished_at": now_iso(),
                }
            ).eq("id", job_id).execute()
            return "ok" if ok else "fail"

        proc = subprocess.run(
            cmd,
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=int(payload.get("timeout_sec") or 1800),
            env={**os.environ, "KURASHIFT_JOB_ID": str(job_id)},
        )
        log = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        ok = proc.returncode == 0
        result = {"returncode": proc.returncode, "cmd": cmd}
        # Optional JSON line from child: KURASHIFT_RESULT:{...}
        for line in (proc.stdout or "").splitlines():
            if line.startswith("KURASHIFT_RESULT:"):
                try:
                    result["parsed"] = json.loads(line[len("KURASHIFT_RESULT:") :])
                except json.JSONDecodeError:
                    pass
        result = merge_result_preserving_ack(sb, job_id, result, payload)
        sb.table("kurashift_jobs").update(
            {
                "status": "succeeded" if ok else "failed",
                "log_text": log[-50000:],
                "result": result,
                "error_text": None
                if ok
                else job_error_text(proc.stdout or "", proc.stderr or "", proc.returncode, 4000),
                "artifacts": (result.get("parsed") or {}).get("artifacts") or [],
                "finished_at": now_iso(),
            }
        ).eq("id", job_id).execute()
        return "ok" if ok else "fail"
    except Exception as e:  # noqa: BLE001
        sb.table("kurashift_jobs").update(
            {
                "status": "failed",
                "error_text": str(e)[:4000],
                "finished_at": now_iso(),
            }
        ).eq("id", job_id).execute()
        return "error"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--once", action="store_true", help="process at most one queued job")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument(
        "--reap-stale-minutes",
        type=int,
        default=30,
        help="running がこの分数を超えたら failed（0で無効）",
    )
    args = ap.parse_args()

    sb = sb_client()
    if args.reap_stale_minutes > 0 and not args.dry_run:
        n = reap_stale_running(sb, minutes=args.reap_stale_minutes)
        if n:
            print(f"# reaped stale running={n}")
    q = sb.table("kurashift_jobs").select("*").eq("status", "queued")
    if inquiry_send_stopped():
        # 全停止中は問合せ送信ジョブを飛ばし、他の定型ジョブだけ進める
        q = q.neq("job_type", INQUIRY_SEND_JOB)
    q = q.order("created_at").limit(1 if args.once else args.limit)
    rows = q.execute().data or []
    if not rows:
        print("# no queued jobs")
        return 0
    for row in rows:
        run_one(sb, row, dry_run=args.dry_run)
        if args.once:
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
