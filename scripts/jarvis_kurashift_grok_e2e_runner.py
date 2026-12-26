#!/usr/bin/env python3
"""Grok × estate × KURASHIFT パイプライン通しテスト（Phase 5）。

何をする:
  架空の fixture 物件（所在に E2E-GROK-KURASHIFT の印）で、次を順に通して確かめる。
    1. jarvis_grok_report_mail.py --send で Grok 調査レポートを estate 受信箱へ送る（★実送信・内部宛のみ）
    2. jarvis_kurashift_property_mail_match.py --grok-only --apply で取り込み（★Supabase 書込。最大5回・4秒おき）
    3. 取り込まれた案件の status・聞く価値・倍率・ハザードを確かめる
    4. jarvis_kurashift_re_inquiry.py の --preview-deal-id（表示のみ）と
       --send-deal-id … --dry-run（対外の第一問合せは送らない）
    5. --poll-replies（Gmail 読み取り。新着0件でよい）
    6. fixture の問合せ・返信を kurashift_re_deal_messages に入れる（★Supabase 書込・Gmail 送信なし）
    7. --build-ops-pack で ops パック（相談）を作る（★Supabase 書込）
  最後に「KURASHIFT_RESULT:{json}」を1行出す。後片付けは --cleanup。

実送信・書込がある所（★）:
  - 手順1 は estate 受信箱への実メール送信（--skip-send で省略可）。対外宛には送らない。
  - 手順2・6・7 と --cleanup は Supabase（kurashift_re_deals / _deal_messages / kurashift_consultations）を書き換える。
  - --dry-run は何も送らず Supabase にも触れない（流れと呼ぶコマンドを表示するだけ）。

オプション:
  --dry-run       送信・Supabase・子スクリプトの実行をせず、手順とコマンドだけ表示（鍵が無くても動く）
  --skip-send     手順1 を飛ばす（既に送ったレポートを --report-id で再検証する時）
  --report-id ID  既存の report_id で再検証（無ければ E2E-YYYYmmdd-HHMMSS）
  --cleanup       E2E の印が付いた案件とそのメッセージ・相談を削除（★削除）。--dry-run と併用で対象の表示だけ

必要な設定（値はリポに書かない。見本は config/personal.example.env）:
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（秘密・必須。--dry-run では不要）
      環境変数に無ければ、秘密の .env（JARVIS_PRIVATE_ENV_FILE、無ければ <リポ>/.env.jarvis_private）から補う。
      環境変数に在る値は上書きしない。値は表示しない。子スクリプトにも環境変数として渡る。
  KURASHIFT_E2E_PYTHON（任意）子スクリプトを動かす Python。無ければ JARVIS_PYTHON_MAC、
      それも無ければ今動いている Python（sys.executable）。
  GMAIL_ESTATE_EMAIL（任意）fixture メッセージの estate 側アドレス（DB に入る表示用だけ。送信には使わない）。
      無ければ estate@example.com。
  KURASHIFT_E2E_AREA（任意）fixture の所在に入れる市の名前。取込側の CITY_HINTS にある名前にする。既定は 岡崎。
  Gmail の token（token_estate.json 等）は子スクリプトが従来どおり読む。

終了コード:
  0 PASS（--dry-run・--cleanup も 0）
  1 FAIL（案件が取り込まれない・確認項目が合わない・ops パックが作れない）
  2 必要な環境変数が無い（足りない名前と設定のしかたを表示）

画面:
  ブラウザ・Selenium・画面ロック解除は使わない（このファイルは subprocess と supabase だけ。
  子スクリプトも Gmail API と Supabase だけ）。ssh や launchd、画面ロック中でも同じに動く。

起動例:
  cd <リポ> && set -a && source .env.jarvis_private && set +a   # source しなくても .env から補う
  python3 scripts/jarvis_kurashift_grok_e2e_runner.py --dry-run
  python3 scripts/jarvis_kurashift_grok_e2e_runner.py
  python3 scripts/jarvis_kurashift_grok_e2e_runner.py --cleanup --dry-run
  python3 scripts/jarvis_kurashift_grok_e2e_runner.py --cleanup
  （supabase・Google API の入った Python で。従来の venv を使うなら KURASHIFT_E2E_PYTHON か JARVIS_PYTHON_MAC に指定）
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping, MutableMapping, Optional

REPO = Path(__file__).resolve().parents[1]
E2E_MARKER = "E2E-GROK-KURASHIFT"
SUPABASE_KEYS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
PYTHON_ENVS = ("KURASHIFT_E2E_PYTHON", "JARVIS_PYTHON_MAC")
ESTATE_EMAIL_ENV = "GMAIL_ESTATE_EMAIL"
ESTATE_EMAIL_DEFAULT = "estate@example.com"
AREA_ENV = "KURASHIFT_E2E_AREA"
AREA_DEFAULT = "岡崎"
E2E_AGENT_EMAIL = "e2e-agent@example.com"
INGEST_TRIES = 5
INGEST_WAIT_SEC = 4


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _env(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def resolve_python(env: Optional[Mapping[str, str]] = None) -> str:
    """子スクリプト用の Python: KURASHIFT_E2E_PYTHON → JARVIS_PYTHON_MAC → sys.executable。"""
    e = _env(env)
    for k in PYTHON_ENVS:
        v = (e.get(k) or "").strip()
        if v:
            return str(Path(v).expanduser())
    return sys.executable


def estate_email(env: Optional[Mapping[str, str]] = None) -> str:
    return (_env(env).get(ESTATE_EMAIL_ENV) or "").strip() or ESTATE_EMAIL_DEFAULT


def e2e_area(env: Optional[Mapping[str, str]] = None) -> str:
    return (_env(env).get(AREA_ENV) or "").strip() or AREA_DEFAULT


def private_env_file(env: Optional[Mapping[str, str]] = None) -> Path:
    val = (_env(env).get("JARVIS_PRIVATE_ENV_FILE") or "").strip()
    if val:
        return Path(val).expanduser()
    return REPO / ".env.jarvis_private"


def parse_env_text(text: str) -> dict[str, str]:
    """KEY=VALUE の行だけ読む（export 付き・引用符付きも可。コメント・空行は飛ばす）。"""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            out[key] = val
    return out


def missing_supabase_keys(env: Optional[Mapping[str, str]] = None) -> list[str]:
    e = _env(env)
    return [k for k in SUPABASE_KEYS if not (e.get(k) or "").strip()]


def load_supabase_env(
    env_file: Optional[Path] = None, env: Optional[MutableMapping[str, str]] = None
) -> bool:
    """Supabase の URL・鍵が環境変数に無い時だけ、秘密の .env から補う（在る値は上書きしない）。

    戻り値: .env を読んだら True。値は表示しない。
    """
    e: MutableMapping[str, str] = os.environ if env is None else env
    if not missing_supabase_keys(e):
        return False
    path = env_file or private_env_file(e)
    if not path.is_file():
        return False
    try:
        vals = parse_env_text(path.read_text(encoding="utf-8"))
    except OSError:
        return False
    for k in SUPABASE_KEYS:
        if not (e.get(k) or "").strip() and vals.get(k):
            e[k] = vals[k]
    return True


def missing_env_message(missing: list[str], env: Optional[Mapping[str, str]] = None) -> str:
    return (
        f"必要な環境変数がありません: {', '.join(missing)}\n"
        f"  秘密の .env（{private_env_file(env)}）に書くか、\n"
        "  cd <リポ> && set -a && source .env.jarvis_private && set +a で読み込んでから動かしてください。\n"
        "  値はチャット・Slack・リポに書かないこと。流れだけ見るなら --dry-run（鍵不要）。"
    )


def sb_client(env: Optional[Mapping[str, str]] = None):
    e = _env(env)
    missing = missing_supabase_keys(e)
    if missing:
        print(missing_env_message(missing, e), file=sys.stderr)
        raise SystemExit(2)
    from supabase import create_client

    return create_client(e["JARVIS_SUPABASE_URL"], e["JARVIS_SUPABASE_SERVICE_ROLE_KEY"])


def fixture_body(report_id: str, area: str = AREA_DEFAULT) -> str:
    """架空の物件の Grok レポート（所在・数値はすべて試験用の仮の値）。"""
    return f"""---
source: grok_bot
bot: 物件調査
report_id: {report_id}
e2e: {E2E_MARKER}
---

## 物件
- 所在: {area}市（{E2E_MARKER}・架空・対外送信禁止）
- 価格_万: 1200
- 土地面積: 150㎡
- 建物: 戸建 築40年
- 駐車場: あり
- URL: https://example.com/e2e-test-only

## 土地評価
- 方式: 倍率
- 路線価_万円_坪: 12
- 倍率: 1.2
- 土地積算_万円: 1300
- 土地値100%_比率: 108%
- 土地値100%判定: 聞く
- 根拠URL: https://www.chikamap.jp/chikamap/Map

## ハザード（重ねるハザードマップ）
- 調査URL: https://disaportal.gsi.go.jp/maps/
- 洪水: なし
- 土砂: なし
- 高潮: なし
- 内水: なし
- 評価: OK
- 根拠URL: https://disaportal.gsi.go.jp/maps/

## 人口（チャプロ軸）
- 評価: 安全
- 表: 人口横ばい・世帯数微増

## 総合
- 聞く価値: 聞く
- 理由1行: E2E通しテスト用（倍率・土地値108%・HZ OK）
"""


def report_subject(area: str = AREA_DEFAULT) -> str:
    return f"[Grok調査] {area} {E2E_MARKER}"


Runner = Callable[..., subprocess.CompletedProcess]


def run_cmd(
    args: list[str],
    *,
    check: bool = True,
    python: Optional[str] = None,
    runner: Runner = subprocess.run,
) -> subprocess.CompletedProcess:
    cmd = [python or resolve_python(), *args]
    print(f"# run: {' '.join(cmd)}", file=sys.stderr)
    cp = runner(cmd, cwd=str(REPO), capture_output=True, text=True, env=None)
    if cp.stdout:
        print(cp.stdout, end="")
    if cp.stderr:
        print(cp.stderr, end="", file=sys.stderr)
    if check and cp.returncode != 0:
        raise RuntimeError(f"command failed rc={cp.returncode}: {' '.join(args)}")
    return cp


def find_deal_by_report_id(sb, report_id: str) -> dict | None:
    rows = (
        sb.table("kurashift_re_deals")
        .select("*")
        .eq("source", "mail_grok")
        .order("created_at", desc=True)
        .limit(50)
        .execute()
        .data
        or []
    )
    for r in rows:
        grok = (r.get("summary_json") or {}).get("grok") or {}
        if grok.get("report_id") == report_id:
            return r
        if E2E_MARKER in str(r.get("title") or ""):
            return r
    return None


def fixture_messages(deal_id: str, estate: str, now: str) -> tuple[str, list[dict]]:
    thread_id = f"e2e-thread-{deal_id[:8]}"
    rows = [
        {
            "deal_id": deal_id,
            "kind": "first_inquiry",
            "direction": "outbound",
            "gmail_id": f"e2e-out-{deal_id[:8]}",
            "thread_id": thread_id,
            "subject": "物件資料のご依頼（E2Eテスト）",
            "body_text": "E2E fixture outbound（送信なし）",
            "from_email": estate,
            "to_email": E2E_AGENT_EMAIL,
            "occurred_at": now,
            "payload": {"account": "mail_estate", "e2e": True},
        },
        {
            "deal_id": deal_id,
            "kind": "reply",
            "direction": "inbound",
            "gmail_id": f"e2e-in-{deal_id[:8]}",
            "thread_id": thread_id,
            "subject": "Re: 物件資料のご依頼（E2Eテスト）",
            "body_text": "E2E fixture inbound — 資料送付可否の返信サンプル",
            "from_email": E2E_AGENT_EMAIL,
            "to_email": estate,
            "occurred_at": now,
            "payload": {"e2e": True},
        },
    ]
    return thread_id, rows


def seed_fixture_thread(sb, deal: dict, *, estate: Optional[str] = None) -> None:
    """ops パック用に fixture 問合せ＋返信を DB に載せる（Gmail 送信なし）。"""
    deal_id = deal["id"]
    now = now_iso()
    thread_id, rows = fixture_messages(deal_id, estate or estate_email(), now)
    for row in rows:
        try:
            sb.table("kurashift_re_deal_messages").insert(row).execute()
        except Exception as e:
            if "duplicate" not in str(e).lower() and "23505" not in str(e):
                raise
    sb.table("kurashift_re_deals").update(
        {
            "inquiry_status": "has_reply",
            "inquiry_thread_id": thread_id,
            "updated_at": now,
        }
    ).eq("id", deal_id).execute()


def is_e2e_deal(sb, row: dict) -> bool:
    if E2E_MARKER in str(row.get("title") or ""):
        return True
    got = (
        sb.table("kurashift_re_deals")
        .select("summary_json")
        .eq("id", row["id"])
        .single()
        .execute()
        .data
        or {}
    )
    sj = got.get("summary_json") or {}
    return sj.get("e2e") == E2E_MARKER or E2E_MARKER in str(
        (sj.get("grok") or {}).get("location") or ""
    )


def cleanup_e2e(sb, *, dry_run: bool = False) -> int:
    rows = (
        sb.table("kurashift_re_deals")
        .select("id, title")
        .eq("source", "mail_grok")
        .limit(100)
        .execute()
        .data
        or []
    )
    n = 0
    for r in rows:
        if not is_e2e_deal(sb, r):
            continue
        did = r["id"]
        n += 1
        if dry_run:
            print(f"  (dry-run) would clean deal {did[:8]} …")
            continue
        sb.table("kurashift_re_deal_messages").delete().eq("deal_id", did).execute()
        cons = (
            sb.table("kurashift_consultations")
            .select("id")
            .contains("metadata", {"deal_id": did})
            .execute()
            .data
            or []
        )
        for c in cons:
            sb.table("kurashift_consultations").delete().eq("id", c["id"]).execute()
        sb.table("kurashift_re_deals").delete().eq("id", did).execute()
        print(f"  cleaned deal {did[:8]} …")
    verb = "would remove" if dry_run else "removed"
    print(f"📎 e2e cleanup: {verb} {n} deal(s)")
    return n


def planned_commands(report_id: str, *, skip_send: bool, area: str) -> list[list[str]]:
    """実行する子スクリプトの引数（--dry-run の表示とテスト用）。<deal_id> は取込後に決まる。"""
    cmds: list[list[str]] = []
    if not skip_send:
        cmds.append(
            [
                "scripts/jarvis_grok_report_mail.py",
                "--file",
                "<tmp>.md",
                "--subject",
                report_subject(area),
                "--send",
            ]
        )
    cmds += [
        ["scripts/jarvis_kurashift_property_mail_match.py", "--grok-only", "--apply", "--days", "3"],
        ["scripts/jarvis_kurashift_re_inquiry.py", "--preview-deal-id", "<deal_id>"],
        [
            "scripts/jarvis_kurashift_re_inquiry.py",
            "--send-deal-id",
            "<deal_id>",
            "--to",
            E2E_AGENT_EMAIL,
            "--dry-run",
        ],
        ["scripts/jarvis_kurashift_re_inquiry.py", "--poll-replies", "--deal-id", "<deal_id>"],
        ["scripts/jarvis_kurashift_re_inquiry.py", "--build-ops-pack", "--deal-id", "<deal_id>"],
    ]
    return cmds


def print_dry_run(report_id: str, *, skip_send: bool, area: str, python: str) -> None:
    print(f"📎 Grok E2E dry-run（送信・Supabase・子スクリプトの実行なし） report_id={report_id}")
    print(f"# python: {python}")
    for cmd in planned_commands(report_id, skip_send=skip_send, area=area):
        print("# would run: " + " ".join([python, *cmd]))
    print("# would seed: kurashift_re_deal_messages に fixture の問合せ・返信 2件（Gmail 送信なし）")
    missing = missing_supabase_keys()
    if missing:
        print(f"# 注意: 本番の実行には {', '.join(missing)} が必要（今は未設定）")


def main(
    argv: Optional[list[str]] = None,
    *,
    sb_factory: Callable[[], object] = sb_client,
    runner: Runner = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    ap = argparse.ArgumentParser(
        description="Grok × estate × KURASHIFT の通しテスト（詳しくはファイル先頭の説明）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "★ 引数なしの実行は estate 受信箱への実送信と Supabase 書込がある。"
            "まず --dry-run で流れを確かめる。"
        ),
    )
    ap.add_argument("--dry-run", action="store_true", help="送信・Supabase・子スクリプトの実行をせず手順だけ表示")
    ap.add_argument("--skip-send", action="store_true", help="Grok レポート送信をスキップ（再取込のみ）")
    ap.add_argument("--report-id", default="", help="既存 report_id で再検証")
    ap.add_argument("--cleanup", action="store_true", help="E2E fixture 案件を削除（--dry-run 併用で対象の表示だけ）")
    args = ap.parse_args(argv)

    python = resolve_python()
    area = e2e_area()
    report_id = args.report_id or datetime.now().strftime("E2E-%Y%m%d-%H%M%S")

    if args.dry_run and not args.cleanup:
        print_dry_run(report_id, skip_send=args.skip_send, area=area, python=python)
        return 0

    load_supabase_env()
    sb = sb_factory()

    if args.cleanup:
        cleanup_e2e(sb, dry_run=args.dry_run)
        return 0

    def run(a: list[str]) -> subprocess.CompletedProcess:
        return run_cmd(a, python=python, runner=runner)

    steps: list[dict] = []

    if not args.skip_send:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".md", delete=False, encoding="utf-8"
        ) as tf:
            tf.write(fixture_body(report_id, area))
            tf_path = tf.name
        try:
            run(
                [
                    "scripts/jarvis_grok_report_mail.py",
                    "--file",
                    tf_path,
                    "--subject",
                    report_subject(area),
                    "--send",
                ]
            )
            steps.append({"step": "grok_report_send", "ok": True, "report_id": report_id})
        finally:
            Path(tf_path).unlink(missing_ok=True)
    else:
        steps.append({"step": "grok_report_send", "ok": True, "skipped": True})

    deal = None
    for attempt in range(INGEST_TRIES):
        run(
            [
                "scripts/jarvis_kurashift_property_mail_match.py",
                "--grok-only",
                "--apply",
                "--days",
                "3",
            ]
        )
        deal = find_deal_by_report_id(sb, report_id)
        if deal:
            break
        if attempt < INGEST_TRIES - 1:
            sleep(INGEST_WAIT_SEC)
    steps.append({"step": "mail_grok_ingest", "ok": bool(deal)})
    if not deal:
        print(
            f"KURASHIFT_RESULT:{json.dumps({'ok': False, 'error': 'deal not found', 'report_id': report_id}, ensure_ascii=False)}"
        )
        return 1

    deal_id = deal["id"]
    grok = (deal.get("summary_json") or {}).get("grok") or {}
    checks = {
        "status_viewing": deal.get("status") == "viewing",
        "listen_聞く": grok.get("listen_value") == "聞く",
        "land_bairitsu": "倍率" in str(grok.get("land_method") or ""),
        "hazard_ok": grok.get("hazard_eval") == "OK",
    }
    steps.append({"step": "deal_assertions", "ok": all(checks.values()), "checks": checks, "deal_id": deal_id})
    if not all(checks.values()):
        print(json.dumps(steps, ensure_ascii=False, indent=2))
        return 1

    prev_cp = run(["scripts/jarvis_kurashift_re_inquiry.py", "--preview-deal-id", deal_id])
    prev_ok = "from_account" in prev_cp.stdout and "estate" in prev_cp.stdout
    bairitsu_ok = "倍率地域" in prev_cp.stdout or "固定資産" in prev_cp.stdout
    steps.append(
        {
            "step": "inquiry_preview",
            "ok": prev_ok and bairitsu_ok,
            "from_estate": prev_ok,
            "bairitsu_block": bairitsu_ok,
        }
    )

    dry_cp = run(
        [
            "scripts/jarvis_kurashift_re_inquiry.py",
            "--send-deal-id",
            deal_id,
            "--to",
            E2E_AGENT_EMAIL,
            "--dry-run",
        ]
    )
    steps.append({"step": "inquiry_send_dry_run", "ok": "dry_run" in dry_cp.stdout})

    run(["scripts/jarvis_kurashift_re_inquiry.py", "--poll-replies", "--deal-id", deal_id])
    steps.append({"step": "poll_replies", "ok": True, "note": "real poll; 0 new is OK"})

    seed_fixture_thread(sb, deal)
    steps.append({"step": "seed_fixture_messages", "ok": True})

    pack_cp = run(["scripts/jarvis_kurashift_re_inquiry.py", "--build-ops-pack", "--deal-id", deal_id])
    cid = ""
    for line in pack_cp.stdout.splitlines():
        if line.startswith("KURASHIFT_RESULT:"):
            payload = json.loads(line.split(":", 1)[1])
            cid = str(payload.get("consultation_id") or "")
    steps.append({"step": "ops_pack", "ok": bool(cid), "consultation_id": cid})

    all_ok = all(s.get("ok") for s in steps)
    result = {
        "ok": all_ok,
        "report_id": report_id,
        "deal_id": deal_id,
        "consultation_id": cid,
        "steps": steps,
        "cleanup": "python3 scripts/jarvis_kurashift_grok_e2e_runner.py --cleanup",
    }
    print(f"\n📎 Grok E2E {'PASS' if all_ok else 'FAIL'}")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"KURASHIFT_RESULT:{json.dumps(result, ensure_ascii=False)}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
