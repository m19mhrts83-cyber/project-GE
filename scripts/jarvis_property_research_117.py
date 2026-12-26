#!/usr/bin/env python3
"""117 物件調査代行係 — 試運転（第1段・2026-12-06）。

工程の正本: docs/AIエージェントチーム/100_連絡・物件動向把握室/117_物件調査代行係/flow.json
（工程の番号は flow.json の「工程00〜12」＝画面の 1〜13）

試運転の約束（大佐 2026-12-06）:
  - 書き込み先はすべて非公開の試運転用フォルダ（既定 ~/.jarvis_state/117/、JARVIS_117_STATE_DIR で変更可）。
  - KURASHIFT deals・Slack・定時の登録・114/511 には触らない。「本番なら何をどこへ書いたか」を記録するだけ。
  - 実行時に AI を呼ばない（工程05 の調査は人／AI が手で行い、結果ファイルを finish に渡す）。

書き込みの段（--mode・松野さん決定 2026-12-06）:
  - trial（既定）: 上の試運転のまま。Supabase には何も書かない。
  - dry-run: 書かずに「KURASHIFT deals への upsert」と「117 台帳（property_research_117_runs）の1行」を
    DRY_RUN: で始まる行に出す。環境変数があれば照合（insert か update か）のために deals を読むだけ読む。
  - apply: 114 と同じ接続（jarvis_property_gate_lib.sb_client・JARVIS_SUPABASE_URL＋service_role）で
    kurashift_re_deals に upsert（同じ物件の指紋 property_fingerprint があれば update、無ければ insert）し、
    117 台帳に回ごとに1行書く（run_id で upsert）。定時・本番の初回は大佐が松野さんの確認後に行う。

候補の自動作成（2026-12-08 松野さん決定: 定時は apply・1日5件・紹介フォーム由来も含める）:
  dry-run／apply の回は工程04 で KURASHIFT deals の未調査の新着から候補を作る（読むだけ・AI なし。
  week_plan.yaml の candidate_source）。読めない日は失敗。trial は手入れの候補ファイルだけ（上限 trial_limit）。
  定時: prepare --as orca --trigger schedule --mode apply

  # 工程00〜04: 起動 → 担当表 → 稼働確認 → 担当確保 → 対象選定。調査の依頼ファイルを書いて止まる
  python scripts/jarvis_property_research_117.py prepare --as orca --trigger manual
  # 工程05 は手で（依頼ファイルに沿って公開情報だけを調べ、結果 JSON を書く）
  # 工程06〜12: 点検 → 取込（試運転は非公開ファイルへ）→ 114 の振分を手元で確認 → 日次報告 → 担当権返却 → 終了
  python scripts/jarvis_property_research_117.py finish --run-id RUN --research PATH
  python scripts/jarvis_property_research_117.py finish --run-id RUN --research PATH --mode dry-run
  python scripts/jarvis_property_research_117.py weekly   # 工程10（器だけ・AI を呼ばない集計）
  python scripts/jarvis_property_research_117.py status
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

REPO = Path(__file__).resolve().parents[1]
AGENT_DIR = REPO / "docs" / "AIエージェントチーム" / "100_連絡・物件動向把握室" / "117_物件調査代行係"
WEEK_PLAN = AGENT_DIR / "config" / "week_plan.yaml"
JST = timezone(timedelta(hours=9))
AGENTS = ("hawk", "orca", "banto", "matsuno")
TRIGGERS = ("manual", "schedule", "stop_notice")

# 工程05 で調べる項目（flow.json n06: 価格・表面利回り・路線価土地値・浸水・耐震・再建築・調整区域・接道）
REQUIRED_FIELDS = (
    "price_man",
    "yield_pct",
    "land_value_man",
    "land_ratio_pct",
    "land_method",
    "hazard_flood",
    "seismic",
    "rebuild",
    "urbanization",
    "road_access",
)
NUMERIC_FIELDS = ("price_man", "yield_pct", "land_value_man", "land_ratio_pct")
UNKNOWN = "不明"
DRY_RUN_NOTE = "試運転: 本番の書き込みはしていない"
MODES = ("trial", "dry-run", "apply")
DEALS_TABLE = "kurashift_re_deals"
LEDGER_TABLE = "property_research_117_runs"
# kurashift_re_deals.source の check 制約に orca が無い（20260822 時点）。列は other にして、
# 117 の代行分であることは summary_json.source / research_source=orca で持つ（114 の is_orca_source が読む）
DEAL_SOURCE_COLUMN = "other"
TITLE_MARK = "[117調査]"
HAWK_SHIFT_MAX_DAYS = 7  # 振り替えの記録を見る日数（週枠1回分。回復の「在」が書かれなくても8日目には効かない）


# ---------------------------------------------------------------- 置き場・時刻


def state_dir() -> Path:
    d = Path(os.environ.get("JARVIS_117_STATE_DIR") or Path.home() / ".jarvis_state" / "117")
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def now() -> datetime:
    fixed = os.environ.get("JARVIS_117_NOW")  # テスト用
    return datetime.fromisoformat(fixed) if fixed else datetime.now(JST)


def iso(dt: datetime | None = None) -> str:
    return (dt or now()).isoformat(timespec="seconds")


def read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise SystemExit(f"読取失敗: {path.name}（壊れたファイルを空として扱わない）")


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def short_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


@contextmanager
def file_lock(name: str) -> Iterator[bool]:
    """重ねて起動しても二重に処理しない（取れなければ False）。"""
    path = state_dir() / name
    with open(path, "a+", encoding="utf-8") as f:
        if fcntl is None:  # pragma: no cover
            yield True
            return
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def load_plan(path: Path = WEEK_PLAN) -> dict[str, Any]:
    import yaml

    try:
        plan = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        owners = {int(k): str(v) for k, v in (plan.get("weekday_owner") or {}).items()}
        if sorted(owners) != list(range(7)) or any(v not in AGENTS for v in owners.values()):
            raise ValueError("weekday_owner")
        plan["weekday_owner"] = owners
        return plan
    except Exception as e:  # 読めない設定を「既定値」で埋めない
        raise SystemExit(f"担当表を読めない（{type(e).__name__}）: {path.name}") from e


# ---------------------------------------------------------------- 1件の回の記録


def run_path(run_id: str) -> Path:
    return state_dir() / "runs" / f"{run_id}.json"


def load_run(run_id: str) -> dict[str, Any]:
    run = read_json(run_path(run_id), None)
    if not isinstance(run, dict):
        raise SystemExit(f"回が見つからない: {run_id}")
    return run


def save_run(run: dict[str, Any]) -> None:
    run["updated_at"] = iso()
    write_json(run_path(run["run_id"]), run)


def stage(run: dict[str, Any], key: str, result: str, **detail: Any) -> dict[str, Any]:
    """工程ごとの結果（うまくいった／一部だけ／だめだった）を残す。"""
    row = {"result": result, "at": iso(), **detail}
    run.setdefault("stages", {})[key] = row
    return row


# ---------------------------------------------------------------- 工程00 起動


def step00_start(trigger: str, executor: str, mode: str = "trial", is_test: bool = False) -> dict[str, Any]:
    t = now()
    run_id = f"117-{t.strftime('%Y%m%d-%H%M%S')}-{executor}-{os.urandom(2).hex()}"
    leftovers: dict[str, Any] = {}
    pending = read_json(state_dir() / "pending_imports.json", [])
    if pending:
        leftovers["pending_imports"] = len(pending)
    # 前の回が終わっていなければ「途中停止」として記録する（正常0件と混ぜない）
    stopped = []
    for p in sorted((state_dir() / "runs").glob("*.json")) if (state_dir() / "runs").is_dir() else []:
        r = read_json(p, {})
        claim = r.get("claim") or {}
        alive = claim.get("expires_at") and datetime.fromisoformat(claim["expires_at"]) > now()
        if r.get("final_status") is None and r.get("run_id") and not alive:  # 調査待ちの回は期限まで残す
            r["final_status"] = "途中停止"
            r.setdefault("stages", {})["n13"] = {"result": "だめ", "at": iso(), "note": "次の回の起動で途中停止と判定"}
            save_run(r)
            append_jsonl(state_dir() / "daily_log.jsonl", _daily_row(r))
            if r.get("mode") == "apply":  # 本番の回だけ、次の台帳書き込みで一緒に送る
                append_jsonl(_ledger_pending_path(), ledger_row(r))
            stopped.append(r["run_id"])
    if stopped:
        leftovers["stopped_runs"] = stopped
    run = {"run_id": run_id, "agent_id": "117", "executor": executor, "trigger": trigger,
           "date": t.strftime("%Y-%m-%d"), "weekday": t.weekday(), "created_at": iso(t),
           "final_status": None, "would_write": [], "counts": {}, "mode": mode, "is_test": is_test}
    ok = trigger in TRIGGERS and executor in AGENTS
    stage(run, "n01", "うまくいった" if ok else "だめ", trigger=trigger, leftovers=leftovers)
    return run


# ---------------------------------------------------------------- 工程01 週間計画・当日予定


def step01_plan(run: dict[str, Any], plan: dict[str, Any]) -> str:
    override = read_json(state_dir() / "override.json", {})
    planned = override.get(run["date"]) or plan["weekday_owner"][run["weekday"]]
    if planned not in AGENTS:
        stage(run, "n02", "一部", note="override.json の担当名が不正", planned=None)
        return ""
    stage(run, "n02", "うまくいった", planned=planned, by_override=bool(override.get(run["date"])),
          plan_version=plan.get("version"))
    run["planned"] = planned
    return planned


# ---------------------------------------------------------------- 工程02 AI使用量・稼働状況


def read_usage(usage_json: str | None, no_usage: bool) -> dict[str, Any] | None:
    if no_usage:
        return None
    if usage_json:
        return read_json(Path(usage_json), None)
    exe = shutil.which("ai-usage") or str(Path.home() / ".local" / "bin" / "ai-usage")
    if not Path(exe).is_file():
        return None
    try:
        out = subprocess.run([exe, "--json"], capture_output=True, text=True, timeout=90)
        return json.loads(out.stdout) if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None


def judge_health(usage: dict[str, Any] | None, plan: dict[str, Any], trigger: str,
                 executor: str, hawk_shift: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """True=動ける／False=止まっている／None=判定できない。使用量だけで正常0件・途中停止を断定しない。"""
    prov = plan.get("provisional") or {}
    h: dict[str, dict[str, Any]] = {}
    c = (usage or {}).get("claude") if isinstance(usage, dict) else None
    if isinstance(c, dict) and c.get("five_hour") and c.get("weekly"):
        f5 = c["five_hour"].get("used_percent")
        wk = c["weekly"].get("used_percent")
        if isinstance(f5, (int, float)) and isinstance(wk, (int, float)):
            stopped = f5 >= prov.get("claude_5h_limit_pct", 90) or wk >= prov.get("claude_week_limit_pct", 95)
            h["orca"] = {"ok": not stopped, "why": f"claude 5h {f5:.0f}%・週 {wk:.0f}%（しきい値は仮・U1）"}
    h.setdefault("orca", {"ok": None, "why": "使用量を読めない（ai-usage）"})
    # ホーク: 止まり予告か、611見張りの自動の振り替え（S1 を Orca へ／ホーク不在）の記録があれば「止まっている」。
    # 記録を読めない時は「判定できない」のまま（読めないことを「振り替えなし」と扱わない）
    if trigger == "stop_notice":
        h["hawk"] = {"ok": False, "why": "止まり予告で起動"}
    elif hawk_shift and hawk_shift.get("shifted"):
        h["hawk"] = {"ok": False, "why": f"S1 を Orca へ振り替え中（{hawk_shift.get('why')}）。ホークの取込は待たない"}
    elif hawk_shift and hawk_shift.get("shifted") is False:
        h["hawk"] = {"ok": None, "why": f"振り替えの記録なし（{hawk_shift.get('why')}）。ホークの稼働は読めない（U1）"}
    else:
        h["hawk"] = {"ok": None, "why": "ホークの使用量・稼働を読む口が無い（U1）"}
    h["banto"] = {"ok": None, "why": "番頭の稼働を読む口が無い（U1）"}
    h["matsuno"] = {"ok": True if executor == "matsuno" else None, "why": "本人が起動した時だけ動ける扱い"}
    return h


def hawk_shift_from_handoffs(rows: list[dict[str, Any]], now_dt: datetime) -> dict[str, Any]:
    """agent_handoffs の行（新しい順でなくてよい）から、ホークの S1 が Orca へ振り替え中かを決める（AI なし）。

    振り替え中 = ホークの「不在」（戻り見込みが未来、または見込み無しで HAWK_SHIFT_MAX_DAYS 以内）か、
                 ホーク→Orca の S1 の交代が最後の「在」より新しく HAWK_SHIFT_MAX_DAYS 以内。試しの行は見ない。
    """
    def ts(r: dict[str, Any]) -> datetime | None:
        try:
            d = datetime.fromisoformat(str(r.get("happened_at") or "").replace("Z", "+00:00"))
            return d if d.tzinfo else d.replace(tzinfo=JST)
        except ValueError:
            return None

    horizon = now_dt - timedelta(days=HAWK_SHIFT_MAX_DAYS)
    live = sorted((r for r in rows if not r.get("is_test") and ts(r) and ts(r) >= horizon), key=ts)
    present = [r for r in live if r.get("kind") == "presence" and r.get("from_agent") == "ホーク"]
    last = present[-1] if present else None
    if last and last.get("result") == "absent":
        until = None
        if last.get("until_at"):
            try:
                until = datetime.fromisoformat(str(last["until_at"]).replace("Z", "+00:00"))
            except ValueError:
                until = None
        if until is None or until > now_dt:
            return {"shifted": True, "why": f"ホーク不在 {ts(last).astimezone(JST):%m/%d %H:%M}〜"
                                            + (f"{until.astimezone(JST):%m/%d %H:%M}" if until else "")}
    since = ts(last) if last and last.get("result") == "present" else horizon
    s1 = [r for r in live if r.get("kind") == "handoff" and r.get("task") == "S1"
          and r.get("from_agent") == "ホーク" and r.get("to_agent") == "Orca" and ts(r) > since]
    if s1:
        return {"shifted": True, "why": f"S1 ホーク→Orca {ts(s1[-1]).astimezone(JST):%m/%d %H:%M}"
                                        f"（{s1[-1].get('reason') or '理由なし'}）"}
    return {"shifted": False, "why": f"直近{HAWK_SHIFT_MAX_DAYS}日の交代ログ"}


def watch_state_path() -> Path:
    return Path(os.environ.get("JARVIS_AI_USAGE_WATCH_STATE")
                or Path.home() / ".local" / "state" / "ai-usage" / "watch_state.json")


def read_hawk_shift(no_usage: bool, saved: str | None = None, offline: bool = False) -> dict[str, Any] | None:
    """ホークの振り替え中か。正は agent_handoffs。読めない時だけ同じ Mac の 611見張りの状態を見る。どちらも読めなければ None。

    saved: agent_handoffs の行の保存（テスト用・JSON 配列）。offline（--usage-json で保存の形を渡した時）はネットを使わない。
    """
    if no_usage:
        return None
    def soft(path: Path) -> Any:  # 壊れた・読めない → None（「振り替えなし」にはしない）
        try:
            return read_json(path, None)
        except SystemExit:
            return None

    if saved:
        rows = soft(Path(saved))
        return hawk_shift_from_handoffs(rows, now()) if isinstance(rows, list) else None
    if offline:
        return None
    try:
        from agent_handoff_log import load_env
        load_env()  # 環境変数か .env.jarvis_private（値は出さない）
    except Exception:  # noqa: BLE001
        pass
    if sb_env_ready():
        try:
            since = (now() - timedelta(days=HAWK_SHIFT_MAX_DAYS)).astimezone(timezone.utc).isoformat()
            res = (sb_connect().table("agent_handoffs")
                   .select("happened_at,kind,task,from_agent,to_agent,result,until_at,reason,is_test")
                   .gte("happened_at", since).order("happened_at", desc=True).limit(500).execute())
            out = hawk_shift_from_handoffs(res.data or [], now())
            out["source"] = "agent_handoffs"
            return out
        except Exception as e:  # noqa: BLE001
            print(f"# agent_handoffs を読めない（{type(e).__name__}）。611見張りの状態を見る", file=sys.stderr)
    st = soft(watch_state_path())
    if not isinstance(st, dict) or "active" not in st:
        return None
    sh = st.get("grok_shift") or {}
    return {"shifted": bool(sh.get("active")), "source": "watch_state",
            "why": f"611見張りの状態（段階 {','.join(sh.get('stages') or []) or '-'}）"}


def step02_health(run: dict[str, Any], health: dict[str, dict[str, Any]]) -> str:
    known = [k for k, v in health.items() if v["ok"] is not None]
    unknown = [k for k, v in health.items() if v["ok"] is None]
    me = health.get(run["executor"], {}).get("ok")
    if me is None:  # 自分すら判定できない → 安全な担当選定ができない（分岐: → 日次報告）
        stage(run, "n03", "だめ", health=health, note="自分の稼働を判定できない")
        return "unjudgeable"
    stage(run, "n03", "うまくいった" if not unknown else "一部", health=health, unknown=unknown, known=known)
    return "ok"


# ---------------------------------------------------------------- 工程03 担当確保・切替（共通担当台帳）


def ledger_path() -> Path:
    return state_dir() / "ledger.json"


def choose_owner(planned: str, executor: str, health: dict[str, dict[str, Any]],
                 plan: dict[str, Any]) -> tuple[str | None, str, int]:
    """戻り値: (確保する担当 or None, 理由, 再選定の回数)。

    曜日ごとの基本の担当が動けない時（工程02 で「止まっている」と判定できた時）だけ、代理の 117（Orca）が入る。
    動けるか分からない時は奪わない。117 自身が動けない日は代行しない（#ai-hub に1行）。
    """
    proxy = str(plan.get("proxy") or "orca")
    if planned == executor:
        if health[executor]["ok"] is False:
            if executor == proxy:
                return None, "117 自身が動けないので今日は代行しない（#ai-hub に1行）", 0
            return None, f"自分が当日の担当だが止まっている（代理は {proxy} が起動して入る）", 0
        return executor, "当日の基本の担当", 0
    planned_ok = health.get(planned, {}).get("ok")
    if planned_ok is not False:
        why = "動ける" if planned_ok else "動けないと確かめられない（U1）"
        return None, f"当日の基本の担当は {planned}（{why}ので代理に入らない）", 0
    if executor != proxy:
        return None, f"{planned} が止まっている。代理は {proxy}（自分ではない）", 1
    if health.get(proxy, {}).get("ok") is False:
        return None, f"{planned} が止まっているが 117 自身も動けないので代行しない（#ai-hub に1行）", 1
    return executor, f"{planned} が止まっているため 117 が代理", 1


def step03_claim(run: dict[str, Any], plan: dict[str, Any], health: dict[str, dict[str, Any]]) -> bool:
    owner, why, reselect = choose_owner(run["planned"], run["executor"], health, plan)
    if owner is None:
        stage(run, "n04", "だめ", reason=why, reselect=reselect, kind="担当外")
        return False
    ttl = float((plan.get("provisional") or {}).get("claim_ttl_hours", 6))
    with file_lock("ledger.lock") as got:
        if not got:
            stage(run, "n04", "だめ", reason="担当台帳を他の処理が使用中", kind="競合")
            return False
        led = read_json(ledger_path(), {"active": None, "history": []})
        act = led.get("active")
        if act:
            expired = datetime.fromisoformat(act["expires_at"]) <= now()
            if not (expired and act.get("holder") == owner):
                kind = "競合（期限切れ・復旧方法は未確認 U4）" if expired else "競合"
                stage(run, "n04", "だめ", reason=f"担当権は {act.get('holder')} が保持中（{act.get('run_id')}）",
                      kind=kind)
                return False
            led["history"].append({**act, "event": "own_expired_reclaimed", "at": iso()})
        claim = {"holder": owner, "run_id": run["run_id"], "claimed_at": iso(),
                 "expires_at": iso(now() + timedelta(hours=ttl))}
        led["active"] = claim
        led["history"].append({**claim, "event": "claimed", "reason": why})
        write_json(ledger_path(), led)
    run["claim"] = claim
    new_claim_take(run, plan, owner)  # 共通の表にも取る（失敗しても止めない・ローカル台帳が判断の正）
    run["would_write"].append({"step": "n04", "target": "共通担当台帳（物理保存先は未確認 U3）",
                               "op": "担当権を確保", "trial_target": "~/.jarvis_state/117/ledger.json"})
    stage(run, "n04", "一部" if reselect else "うまくいった", owner=owner, reason=why, reselect=reselect)
    return True


# ---------------------------------------------------------------- 工程04 新着発掘・未調査物件の選定


def fingerprint(item: dict[str, Any]) -> str:
    """114 と同じ指紋（property_fingerprint → 掲載URL → 名前|価格|所在）。掲載IDそのものは使っていない（U6）。"""
    try:
        from jarvis_kurashift_re_deal_dedupe_merge import deal_fingerprint

        sj = {"listing_url": item.get("listing_url")} if item.get("listing_url") else {}
        return deal_fingerprint({**item, "summary_json": {**sj, **(item.get("summary_json") or {})}}) or ""
    except Exception:
        return str(item.get("property_fingerprint") or item.get("listing_url") or "")


# ---- 候補の自動作成（2026-12-08 松野さん決定: KURASHIFT deals の未調査の新着から・紹介フォーム由来も含める）
# 読むだけ・AI は呼ばない。候補は既存の物件の行（deal_id つき）なので、調べた結果は同じ行へ追記になる。
# 紹介フォーム由来は紹介文・会員情報を候補に持たせない（題名・所在・価格・公開URLだけ）。

SIEVE_CONFIG = REPO / "config" / "kurashift_re_inquiry_auto.yaml"
CANDIDATE_DEFAULTS: dict[str, Any] = {
    "enabled": False, "max_age_days": 14, "statuses": ["info", "viewing"],
    "sources": ["mail_admin", "mail_estate"], "include_intro_form": False, "exclude_researched_days": 30,
}
# ホーク（S1）の調査レポートの写し（自分あてのメールが admin／estate の取込に入ったもの）。元の調査は mail_grok の行にある
GROK_REPORT_COPY_MARK = "[Grok調査]"
RESEARCHED_KEYS = ("grok", "grok_result", "research_source", "research_117", "duplicate_of")
URL_SKIP_HOSTS = ("w3.org", "schemas.microsoft.com", "forms.gle", "docs.google.com", "google.com", "gstatic.com")
DEAL_COLUMNS = "id,title,status,source,area,structure,price_man,yield_pct,match_score,summary_json," \
               "first_seen_at,inquiry_status,property_fingerprint"
_CHUNK = 100


class CandidateReadError(RuntimeError):
    """候補の元を読めない。「未調査なし」とは扱わず工程04 を失敗にする（作業フロー規則6）。"""


def candidate_config(plan: dict[str, Any]) -> dict[str, Any]:
    return {**CANDIDATE_DEFAULTS, **(plan.get("candidate_source") or {})}


def load_sieve() -> dict[str, Any]:
    """114 と同じふるい線（読めなければ空＝ふるいで落とさない。分からない物は除かない）。"""
    try:
        import yaml

        return (yaml.safe_load(SIEVE_CONFIG.read_text(encoding="utf-8")) or {}).get("inquiry_sieve") or {}
    except Exception:
        return {}


def public_listing_url(text: str) -> str:
    import re

    for u in re.findall(r"https?://[^\s\"'<>）)」]+", text or ""):
        host = u.split("/")[2].lower() if len(u.split("/")) > 2 else ""
        if host and not any(host == h or host.endswith("." + h) for h in URL_SKIP_HOSTS):
            return u.rstrip(".,、。")
    return ""


def _sj(d: dict[str, Any]) -> dict[str, Any]:
    return d.get("summary_json") if isinstance(d.get("summary_json"), dict) else {}


def is_researched(d: dict[str, Any]) -> bool:
    sj = _sj(d)
    return any(sj.get(k) for k in RESEARCHED_KEYS) or sj.get("source") == "orca"


def sieve_out(d: dict[str, Any], sieve: dict[str, Any]) -> str:
    """一次ふるいに落ちると分かっている時だけ理由を返す（分からない物は ""＝除かない）。"""
    if not sieve:
        return ""
    area = str(d.get("area") or "")
    text = f"{d.get('title') or ''} {d.get('structure') or ''}"
    places = list(sieve.get("prefectures") or []) + list(sieve.get("area_aliases") or [])
    if area and places and not any(p in area for p in places):
        return "area"
    ng = list(sieve.get("urbanization_control_keywords") or []) + list(sieve.get("no_rebuild_keywords") or [])
    if any(k and k in text for k in ng):
        return "keyword"
    y, mn = _num(d.get("yield_pct")), _num(sieve.get("min_surface_yield_pct"))
    if y is not None and mn is not None and y < mn:
        return "yield"
    price, cap = _num(d.get("price_man")), _num(sieve.get("detached_max_price_man"))
    if "戸建" in text and price is not None and cap is not None and price > cap:
        return "price"
    return ""


def candidate_score(d: dict[str, Any], sieve: dict[str, Any], url: str) -> tuple:
    area = str(d.get("area") or "")
    places = list(sieve.get("prefectures") or []) + list(sieve.get("area_aliases") or [])
    pts = (2 if area and any(p in area for p in places) else 0) + (1 if url else 0)
    return (pts, _num(d.get("match_score")) or 0.0, str(d.get("first_seen_at") or ""))


def _chunks(xs: list[Any]) -> Iterator[list[Any]]:
    for i in range(0, len(xs), _CHUNK):
        yield xs[i:i + _CHUNK]


def fetch_candidate_deals(sb: Any, cfg: dict[str, Any], today: datetime) -> list[dict[str, Any]]:
    since = (today - timedelta(days=int(cfg["max_age_days"]))).astimezone(timezone.utc).isoformat()
    rows: list[dict[str, Any]] = []
    start = 0
    while True:
        res = (sb.table(DEALS_TABLE).select(DEAL_COLUMNS).in_("status", list(cfg["statuses"]))
               .in_("source", list(cfg["sources"])).gte("first_seen_at", since)
               .order("first_seen_at", desc=True).range(start, start + 499).execute())
        page = res.data or []
        rows += page
        if len(page) < 500:
            return rows
        start += 500


def researched_elsewhere(sb: Any, deals: list[dict[str, Any]], cfg: dict[str, Any],
                         today: datetime) -> set[str]:
    """別の場所に調べた印がある deal id（調査欄・ホークの同じ指紋・ループウェア依頼・共通の表の回）。"""
    ids = [str(d["id"]) for d in deals]
    out: set[str] = set()
    for ch in _chunks(ids):
        res = (sb.table("kurashift_re_deal_field_values").select("deal_id").in_("deal_id", ch)
               .in_("source_type", ["grok", "web"]).execute())
        out |= {str(r.get("deal_id")) for r in res.data or []}
        res = sb.table("loopware_deal_requests").select("deal_id").in_("deal_id", ch).execute()
        out |= {str(r.get("deal_id")) for r in res.data or []}
    by_fp: dict[str, list[str]] = {}
    for d in deals:
        fp = str(d.get("property_fingerprint") or "").strip()
        if fp:
            by_fp.setdefault(fp, []).append(str(d["id"]))
    # 指紋は「題名|価格|所在」の形もあり in_ の値に向かない（カンマ等）ので、ホークの行の指紋を全部読んで突き合わせる
    start = 0
    while by_fp:
        res = (sb.table(DEALS_TABLE).select("id,property_fingerprint").eq("source", "mail_grok")
               .order("id").range(start, start + 999).execute())
        page = res.data or []
        for r in page:
            out |= set(by_fp.get(str(r.get("property_fingerprint") or ""), []))
        if len(page) < 1000:
            break
        start += 1000
    since = (today - timedelta(days=int(cfg["exclude_researched_days"]))).date().isoformat()
    res = sb.table("property_research_runs").select("deals_ref").gte("run_date", since).execute()
    for r in res.data or []:
        out |= {str(x) for x in (r.get("deals_ref") or []) if x}
    return out


def build_candidates_from_deals(sb: Any, plan: dict[str, Any], seen: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """候補（並べ済み）と除いた理由の件数。読めない時は CandidateReadError。"""
    cfg = candidate_config(plan)
    try:
        deals = fetch_candidate_deals(sb, cfg, now())
        elsewhere = researched_elsewhere(sb, deals, cfg, now()) if deals else set()
    except Exception as e:
        raise CandidateReadError(type(e).__name__) from e
    sieve = load_sieve()
    from jarvis_kurashift_mail_not_listing import not_listing_reason

    skipped = {"researched": 0, "intro_off": 0, "not_listing": 0, "grok_copy": 0, "inquired": 0, "seen": 0,
               "sieve": 0}
    scored: list[tuple[tuple, dict[str, Any]]] = []
    for d in deals:
        sj = _sj(d)
        intro = bool(sj.get("kamiooya_intro"))
        if intro and not cfg.get("include_intro_form"):
            skipped["intro_off"] += 1
            continue
        # 取込済みの「自分たちの問合せ依頼の控え」「紹介できる物件はない返信」は物件ではない（2026-12-10 松野さん決定）
        if not_listing_reason(str(d.get("title") or ""), str(sj.get("snippet") or ""), is_intro=intro):
            skipped["not_listing"] += 1
            continue
        # ホークの調査レポートの写しは調査済み（2026-12-10 松野さん決定・取込の行は変えない）
        if GROK_REPORT_COPY_MARK in str(d.get("title") or ""):
            skipped["grok_copy"] += 1
            continue
        if is_researched(d) or str(d.get("id")) in elsewhere:
            skipped["researched"] += 1
            continue
        if str(d.get("inquiry_status") or "none") not in ("", "none"):
            skipped["inquired"] += 1
            continue
        fp = fingerprint(d)
        if fp in seen:
            skipped["seen"] += 1
            continue
        if sieve_out(d, sieve):
            skipped["sieve"] += 1
            continue
        url = "" if intro else public_listing_url(str(sj.get("snippet") or ""))
        item = {"kind": "deal", "origin": "intro_form" if intro else "mail", "deal_id": str(d["id"]),
                "property_fingerprint": fp, "title": d.get("title"), "area": d.get("area"),
                "price_man": d.get("price_man"), "listing_url": url or None}
        scored.append((candidate_score(d, sieve, url), item))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [it for _, it in scored], skipped


def step04_select(run: dict[str, Any], plan: dict[str, Any], limit: int | None) -> list[dict[str, Any]]:
    cap = int(plan.get("daily_limit", 5))
    if limit is not None:
        cap = min(cap, max(0, limit))
    mode = run.get("mode") or "trial"
    use_deals = bool(candidate_config(plan).get("enabled")) and mode in ("dry-run", "apply")
    src = state_dir() / "input" / "candidates.json"
    if not src.is_file() and not use_deals:  # 試運転は非公開の候補ファイルだけ（deals は読まない）
        stage(run, "n05", "だめ", reason="候補ファイルが無い（試運転は手入れの候補だけ）", targets=0)
        return []
    raw = read_json(src, []) if src.is_file() else []
    seen = read_json(state_dir() / "seen.json", {})
    items: list[dict[str, Any]] = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
    from_deals: dict[str, Any] = {}
    if use_deals:
        try:
            got, why = build_candidates_from_deals(sb_connect(), plan, seen)
        except (CandidateReadError, Exception, SystemExit) as e:
            reason = str(e) if isinstance(e, CandidateReadError) else type(e).__name__
            run["targets"] = []
            stage(run, "n05", "だめ", reason=f"候補の元（KURASHIFT）を読めない（{reason}）", targets=0,
                  manual=len(items))
            return []
        from_deals = {"found": len(got), "skipped": why,
                      "intro_form": sum(1 for g in got if g.get("origin") == "intro_form")}
        items += got  # 人の持込みが先、deals の候補が後（並べ済み）
    picked: list[dict[str, Any]] = []
    skipped = {"dup": 0, "backlog": 0, "over_cap": 0}
    keys: set[str] = set()
    for item in items:
        if item.get("kind") == "inquiry_backlog":  # 問合せ代行依頼の滞留分は別タスク（V3-3）
            skipped["backlog"] += 1
            continue
        fp = str(item.get("property_fingerprint") or "") if item.get("kind") == "deal" else fingerprint(item)
        if not fp or fp in seen or fp in keys:
            skipped["dup"] += 1
            continue
        if len(picked) >= cap:
            skipped["over_cap"] += 1
            continue
        keys.add(fp)
        picked.append({**item, "target_key": fp})
    run["targets"] = picked
    stage(run, "n05", "うまくいった", targets=len(picked), cap=cap, skipped=skipped, from_deals=from_deals,
          note="0件は正常終了" if not picked else "")
    return picked


def research_request(run: dict[str, Any]) -> dict[str, Any]:
    """工程05 を手で行う人／AI に渡す依頼（非公開フォルダにだけ置く）。"""
    return {
        "run_id": run["run_id"],
        "rules": [
            "公開情報だけを調べる。ログイン・問合せ・資料請求はしない",
            "分からない項目は value を「不明」にして basis に理由を書く（推測で埋めない）",
            "値を書いた項目は basis（根拠）と source_url（公開ページ）を必ず書く",
            "source は orca（117 の代行分）。調査者が替わっても消さない",
            "origin=intro_form（神大家の紹介フォーム由来）は、紹介文・会員情報・紹介者を検索語や外部への依頼に使わない。"
            "所在・種別・価格など物件の特徴だけで公開の掲載を探し、見つからなければ「不明」",
        ],
        "fields": list(REQUIRED_FIELDS),
        "how_to": "config/grok_property_report_format.md（S1 と同じ調べ方: 路線価・重ねるハザードマップ・耐震区分）",
        "targets": [{"target_key": t["target_key"], **{k: t.get(k) for k in ("listing_url", "title", "area", "price_man", "kind", "origin", "deal_id")}}
                    for t in run.get("targets", [])],
        "answer_shape": {"run_id": run["run_id"], "researcher": "orca", "items": [{
            "target_key": "…", "source": "orca", "annual_rent_man": "数値（分かれば）",
            "fields": {f: {"value": "…", "basis": "…", "source_url": "https://…"} for f in REQUIRED_FIELDS}}]},
    }


# ---------------------------------------------------------------- 工程06 点検（AI を呼ばない）


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def check_item(item: dict[str, Any], *, human: bool = False) -> list[str]:
    """不備の理由コード（空＝合格）。"""
    bad: list[str] = []
    src = str(item.get("source") or "").strip().lower()
    if not human and src != "orca":
        bad.append("source_not_orca")
    if human and src not in ("orca", "manual"):
        bad.append("source_missing")
    fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
    for f in REQUIRED_FIELDS:
        cell = fields.get(f)
        if not isinstance(cell, dict) or cell.get("value") in (None, ""):
            bad.append(f"missing:{f}")
            continue
        if not str(cell.get("basis") or "").strip():
            bad.append(f"no_basis:{f}")
        if cell["value"] == UNKNOWN:
            continue
        url = str(cell.get("source_url") or "")
        if not url.startswith(("https://", "http://")):
            bad.append(f"no_source_url:{f}")
        if f in NUMERIC_FIELDS and _num(cell["value"]) is None:
            bad.append(f"not_number:{f}")
    val = {f: _num((fields.get(f) or {}).get("value")) for f in NUMERIC_FIELDS}
    if val["price_man"] and val["land_value_man"] is not None and val["land_ratio_pct"] is not None:
        if abs(val["land_value_man"] / val["price_man"] * 100 - val["land_ratio_pct"]) > 1.0:
            bad.append("calc:land_ratio_pct")
    rent = _num(item.get("annual_rent_man"))
    if val["price_man"] and rent is not None and val["yield_pct"] is not None:
        if abs(rent / val["price_man"] * 100 - val["yield_pct"]) > 0.2:
            bad.append("calc:yield_pct")
    return bad


def observe_gate(item: dict[str, Any]) -> str:
    """311 と同じ AI を呼ばない品質係の記録（scripts/lib/quality_gate.py・観察だけ）。"""
    try:
        from lib import quality_gate as gate

        fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
        sources = {c.get("source_url") for c in fields.values()
                   if isinstance(c, dict) and str(c.get("source_url") or "").startswith("http")}
        res = gate.observe("117", "property_research_check", short_hash(str(item.get("target_key"))),
                           {"readable_count": len(sources), "required": True})
        return res.status if res else "off"
    except Exception:
        return "要確認"


def step05_06_ingest_and_check(run: dict[str, Any], research: dict[str, Any], plan: dict[str, Any]) -> str:
    """工程05 の結果を受け付け、工程06 で点検。不備の物件だけ1回だけ工程05 へ戻す。"""
    targets = {t["target_key"]: t for t in run.get("targets", [])}
    if research.get("run_id") != run["run_id"]:
        stage(run, "n06", "だめ", reason="結果ファイルの run_id が違う")
        return "failed"
    items = [i for i in research.get("items") or [] if i.get("target_key") in targets]
    attempt = int(run.get("research_attempt", 0)) + 1
    run["research_attempt"] = attempt
    results = run.setdefault("research_results", {})
    for it in items:
        human = targets[it["target_key"]].get("kind") == "human"
        results[it["target_key"]] = {"item": it, "bad": check_item(it, human=human), "attempt": attempt,
                                     "gate": observe_gate(it)}
    missing = [k for k in targets if k not in results]
    done = len(targets) - len(missing)
    stage(run, "n06", "うまくいった" if not missing and done else ("一部" if done else "だめ"),
          researcher=research.get("researcher"), received=len(items), missing=len(missing), attempt=attempt)
    failed = [k for k, v in results.items() if v["bad"]]
    passed = [k for k, v in results.items() if not v["bad"]]
    back_max = int((plan.get("retry") or {}).get("research_back_max", 1))
    held: list[str] = []
    if failed and attempt <= back_max:
        run["retry_request"] = {k: results[k]["bad"] for k in failed}
        stage(run, "n07", "一部", passed=len(passed), failed=len(failed), back_to_n06=len(failed),
              reasons={short_hash(k): results[k]["bad"] for k in failed})
        return "retry"
    held = failed
    run["held"] = held
    run["passed"] = passed
    res = "うまくいった" if passed and not held else ("一部" if passed else "だめ")
    stage(run, "n07", res, passed=len(passed), held=len(held), missing=len(missing),
          reasons={short_hash(k): results[k]["bad"] for k in held})
    return "ok" if passed else "all_failed"


# ---------------------------------------------------------------- 工程07 deals へ保存・読み返し（試運転は非公開ファイル）


def deal_row(target: dict[str, Any], item: dict[str, Any], run_id: str) -> dict[str, Any]:
    f = item.get("fields") or {}
    price = _num((f.get("price_man") or {}).get("value"))
    return {
        "id": f"trial-{short_hash(target['target_key'])}",
        "source": "orca",
        "title": target.get("title"),
        "area": target.get("area"),
        "price_man": price if price is not None else target.get("price_man"),
        "listing_url": target.get("listing_url"),
        "property_fingerprint": target["target_key"],
        "deal_id": target.get("deal_id"),  # deals から作った候補は行 ID で照合（同じ行へ追記）
        "summary_json": {"source": "orca", "research_source": "orca", "listing_url": target.get("listing_url"),
                         "research_117": {"run_id": run_id, "fields": f, "researcher": item.get("researcher")}},
    }


# ---- 本番の書き込み（--mode apply）と dry-run。接続は 114 と同じ（jarvis_property_gate_lib.sb_client）


def sb_connect() -> Any:
    """114 と同じ接続（JARVIS_SUPABASE_URL＋JARVIS_SUPABASE_SERVICE_ROLE_KEY）。"""
    from jarvis_property_gate_lib import sb_client

    return sb_client()


def sb_env_ready() -> bool:
    return bool(os.environ.get("JARVIS_SUPABASE_URL") and os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY"))


def fingerprint_index(sb: Any) -> dict[str, str]:
    """既存 deals の指紋 → deal id（物件メール取込 jarvis_kurashift_property_mail_match.build_fingerprint_index と同じ考え方）。

    保存済みの property_fingerprint を優先し、無い行は同じ関数で算出。重複統合で負けた行（duplicate_of）は除く。
    """
    from jarvis_kurashift_re_deal_dedupe_merge import (
        current_fingerprint,
        deal_fingerprint,
        fetch_all_deals,
    )

    index: dict[str, str] = {}
    for d in fetch_all_deals(sb):
        sj = d.get("summary_json") if isinstance(d.get("summary_json"), dict) else {}
        if sj.get("duplicate_of"):
            continue
        fp = deal_fingerprint(d)
        if fp.startswith("id:"):
            continue
        index.setdefault(fp, str(d.get("id")))
        # 価格の直しの前に付いた指紋の行は、今の価格の指紋でも引けるようにする（アイテム613）
        index.setdefault(current_fingerprint(d), str(d.get("id")))
    return index


def deal_match_score(row: dict[str, Any], criteria_blob: str | None) -> float | None:
    """物件メール取込（S1 の [Grok調査] 行）と同じ計算で match_score を出す。

    score_text（題名・地域・価格・調査項目の文）＋ grok_match_score（路線価・浸水の該当）。
    KURASHIFT 千三つの一覧は match_score 順なので、未計算（null）だと一覧に出ない。
    計算の部品を読めない環境（Gmail の部品が無い等）では None（列を入れない）。
    """
    if criteria_blob is None:
        return None
    try:
        from jarvis_kurashift_property_mail_match import grok_match_score, score_text
    except Exception:
        return None
    fields = (row.get("summary_json") or {}).get("research_117", {}).get("fields") or {}
    vals = {k: str((v or {}).get("value") or "") for k, v in fields.items() if isinstance(v, dict)}
    parts = [str(row.get("title") or ""), str(row.get("area") or "")]
    if row.get("price_man") is not None:
        parts.append(f"価格 {row['price_man']:g}万円" if isinstance(row["price_man"], (int, float)) else "")
    labels = {"yield_pct": "表面利回り", "land_value_man": "土地値", "land_ratio_pct": "土地値割合",
              "land_method": "土地評価", "hazard_flood": "浸水", "seismic": "耐震", "rebuild": "再建築",
              "urbanization": "都市計画", "road_access": "接道"}
    for k, label in labels.items():
        v = vals.get(k)
        if v and v != UNKNOWN:
            parts.append(f"{label} {v}")
    grok = {
        "land_method": "路線価" if vals.get("land_method", "").startswith("路線価") else "",
        "route_price_tsubo": vals.get("land_value_man") if vals.get("land_method", "").startswith("路線価") else "",
        "hazard_flood": "該当" if vals.get("hazard_flood") not in (None, "", UNKNOWN, "なし", "該当なし", "対象外")
        and "なし" not in vals.get("hazard_flood", "") else "",
    }
    base, _hits = score_text("\n".join(p for p in parts if p), criteria_blob)
    return grok_match_score(grok, base)


def load_criteria_blob(sb: Any) -> str | None:
    """買い進め条件（S1 の物件メール取込と同じ読み方）。読めない時は None（match_score を付けない）。"""
    try:
        from jarvis_kurashift_property_mail_match import load_criteria_blob as _load

        return _load(sb)
    except Exception:
        return None


def kurashift_insert_payload(row: dict[str, Any], criteria_blob: str | None = None) -> dict[str, Any]:
    """新しい物件として入れる時の行。列 source は other、117 の印は summary_json に持つ。"""
    fields = (row.get("summary_json") or {}).get("research_117", {}).get("fields") or {}
    yld = _num((fields.get("yield_pct") or {}).get("value"))
    title = str(row.get("title") or "").strip() or "（題名なし）"
    out = {
        "title": f"{TITLE_MARK} {title}",
        "source": DEAL_SOURCE_COLUMN,
        "area": row.get("area"),
        "price_man": row.get("price_man"),
        "property_fingerprint": row["property_fingerprint"],
        "summary_json": row["summary_json"],
        "first_seen_at": iso(),
    }
    if yld is not None:
        out["yield_pct"] = yld
    score = deal_match_score(row, criteria_blob)
    if score is not None:
        out["match_score"] = score
    return out


def kurashift_update_patch(current: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """既にある物件へは調査結果だけ足す（題名・列 source・状態は変えない）。"""
    sj = dict(current.get("summary_json") or {}) if isinstance(current.get("summary_json"), dict) else {}
    sj["research_source"] = "orca"  # 114 で必ず B（is_orca_source）
    sj["research_117"] = row["summary_json"]["research_117"]
    if row.get("listing_url") and not sj.get("listing_url"):
        sj["listing_url"] = row["listing_url"]
    patch = {"summary_json": sj, "updated_at": iso()}
    if not str(current.get("property_fingerprint") or "").strip() and not str(row["property_fingerprint"]).startswith("id:"):
        patch["property_fingerprint"] = row["property_fingerprint"]
    return patch


def _readback_ok(got: dict[str, Any] | None, row: dict[str, Any]) -> bool:
    from jarvis_kurashift_re_inquiry_rules import is_orca_source

    if not got or not is_orca_source(got):
        return False
    r117 = (got.get("summary_json") or {}).get("research_117") or {}
    return r117.get("fields") == row["summary_json"]["research_117"]["fields"]


def kurashift_upsert(sb: Any, row: dict[str, Any], index: dict[str, str] | None, *,
                     dry_run: bool, criteria_blob: str | None = None) -> dict[str, Any]:
    """1件を upsert。戻り値: {op: insert/update/same/upsert, ok, deal_id, deal（読み返し）, payload}。

    指紋に一意制約は無い（20260825 の索引は一意でない）ので、DB の on_conflict ではなく
    「指紋で引いて、あれば update・無ければ insert」で重複を避ける（物件メール取込と同じ）。
    """
    fp = row["property_fingerprint"]
    existing = row.get("deal_id") or ((index or {}).get(fp) if index is not None else None)
    if dry_run:
        if index is None and not existing:
            op = "upsert"  # 照合していない（環境変数なし）
            payload: dict[str, Any] = kurashift_insert_payload(row, criteria_blob)
        elif existing:
            op, payload = "update", {"deal_id": existing, "summary_json.research_source": "orca",
                                     "summary_json.research_117": row["summary_json"]["research_117"]}
        else:
            op, payload = "insert", kurashift_insert_payload(row, criteria_blob)
        return {"op": op, "ok": True, "deal_id": existing or row["id"], "payload": payload, "deal": None}
    from jarvis_kurashift_deal_events import insert_deal_event

    if existing:
        cur = sb.table(DEALS_TABLE).select("id,summary_json,property_fingerprint").eq("id", existing).limit(1).execute()
        if not cur.data:
            raise LookupError("deal_not_found")  # 行が消えた時は新しく作らず失敗（次回へ持越し）
        current = cur.data[0]
        prev = ((current.get("summary_json") or {}).get("research_117") or {})
        if prev.get("fields") == row["summary_json"]["research_117"]["fields"] \
                and (current.get("summary_json") or {}).get("research_source") == "orca":
            op = "same"
        else:
            sb.table(DEALS_TABLE).update(kurashift_update_patch(current, row)).eq("id", existing).execute()
            op = "update"
            insert_deal_event(sb, deal_id=existing, event_type="note", actor="jarvis",
                              summary="117 物件調査代行の結果を追記（source=orca）",
                              payload={"run_id": row["summary_json"]["research_117"].get("run_id"), "agent": "117"})
        deal_id = existing
    else:
        ins = sb.table(DEALS_TABLE).insert(kurashift_insert_payload(row, criteria_blob)).execute()
        deal_id = str((ins.data or [{}])[0].get("id") or "")
        op = "insert"
        if index is not None and deal_id:
            index[fp] = deal_id
        if deal_id:
            insert_deal_event(sb, deal_id=deal_id, event_type="created", actor="jarvis",
                              summary="取込: 117 物件調査代行（source=orca）", to_status="info",
                              payload={"source": "orca", "agent": "117"})
            try:  # 段階（依頼デッキ）: 新しい物件だけ candidate。失敗しても取込を止めない
                from jarvis_deal_stage import safe_set_stage

                safe_set_stage(deal_id, "candidate", actor="jarvis_property_research_117",
                               run_id=(row["summary_json"].get("research_117") or {}).get("run_id"))
            except Exception as e:  # noqa: BLE001
                print(f"# deal_stage import/書き込み失敗: {type(e).__name__}")
    back = sb.table(DEALS_TABLE).select("*").eq("id", deal_id).limit(1).execute() if deal_id else None
    got = (back.data or [None])[0] if back is not None else None
    return {"op": op, "ok": _readback_ok(got, row), "deal_id": deal_id, "deal": got}


def emit_dry_run(kind: str, data: dict[str, Any]) -> None:
    print("DRY_RUN:" + json.dumps({"kind": kind, **data}, ensure_ascii=False, default=str))


def step07_import(run: dict[str, Any]) -> list[dict[str, Any]]:
    mode = run.get("mode") or "trial"
    targets = {t["target_key"]: t for t in run.get("targets", [])}
    rows = [deal_row(targets[k], run["research_results"][k]["item"], run["run_id"]) for k in run.get("passed", [])]
    pending = read_json(state_dir() / "pending_imports.json", [])
    rows += [r for r in pending if isinstance(r, dict)]  # 前回の取込失敗分（再調査しない）
    seen = read_json(state_dir() / "seen.json", {})
    store = state_dir() / "kurashift_deals_trial.jsonl"
    imported: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    dup = 0
    ops = {"insert": 0, "update": 0, "same": 0, "upsert": 0}
    fail_keys = set((os.environ.get("JARVIS_117_FAIL_IMPORT") or "").split(","))  # テスト用
    sb: Any = None
    index: dict[str, str] | None = None
    criteria_blob: str | None = None
    if mode in ("apply", "dry-run") and rows:
        if mode == "apply" or sb_env_ready():
            try:
                sb = sb_connect()
                index = fingerprint_index(sb)
                criteria_blob = load_criteria_blob(sb)
            except (Exception, SystemExit) as e:  # 接続できない時は全件を次回へ（再調査しない）
                if mode == "apply":
                    write_json(state_dir() / "pending_imports.json", rows)
                    stage(run, "n08", "だめ", imported=0, failed=len(rows), duplicate=0, from_pending=len(pending),
                          reason=f"KURASHIFT に接続できない（{type(e).__name__}）", mode=mode)
                    run["_imported_rows"] = []
                    return []
                sb, index = None, None
    for row in rows:
        fp = row["property_fingerprint"]
        if seen.get(fp, {}).get("status") == "imported":
            dup += 1
            continue
        if fp in fail_keys:
            failed.append(row)
            continue
        if mode == "trial":
            append_jsonl(store, {**row, "trial_written_at": iso(), "trial_run_id": run["run_id"]})
            back = [json.loads(x) for x in store.read_text(encoding="utf-8").splitlines() if x.strip()]
            got = next((b for b in reversed(back) if b.get("property_fingerprint") == fp), None)
            if not got or got.get("source") != "orca" or got["summary_json"].get("source") != "orca" \
                    or got["summary_json"]["research_117"]["fields"] != row["summary_json"]["research_117"]["fields"]:
                failed.append(row)
                continue
            seen[fp] = {"status": "imported", "run_id": run["run_id"], "at": iso()}
            imported.append(got)
            run["would_write"].append({"step": "n08", "target": "KURASHIFT kurashift_re_deals",
                                       "op": "upsert（同じ指紋は update・無ければ insert）",
                                       "key": short_hash(fp), "source": "orca",
                                       "trial_target": "~/.jarvis_state/117/kurashift_deals_trial.jsonl"})
            continue
        try:
            res = kurashift_upsert(sb, row, index, dry_run=(mode == "dry-run"), criteria_blob=criteria_blob)
        except Exception as e:
            res = {"op": "error", "ok": False, "reason": type(e).__name__}
        if not res.get("ok"):
            failed.append(row)
            continue
        ops[res["op"]] = ops.get(res["op"], 0) + 1
        if mode == "dry-run":
            emit_dry_run("kurashift_upsert", {"run_id": run["run_id"], "op": res["op"], "key": short_hash(fp),
                                              "table": DEALS_TABLE, "payload": res["payload"]})
            imported.append(row)  # 114 の振分の確かめには調査結果つきの行を使う
            continue
        seen[fp] = {"status": "imported", "run_id": run["run_id"], "at": iso(), "deal_id": res["deal_id"]}
        imported.append(res["deal"])
    if mode != "dry-run":  # dry-run は状態を変えない（次の apply で同じ物件をもう一度扱える）
        for k in run.get("held", []):
            seen.setdefault(k, {"status": "held", "run_id": run["run_id"], "at": iso()})
        write_json(state_dir() / "seen.json", seen)
        write_json(state_dir() / "pending_imports.json", failed)
    run["imported_ids"] = [r["id"] for r in imported]
    res_word = "うまくいった" if imported and not failed else ("一部" if imported else "だめ")
    if not rows:
        res_word = "うまくいった"
    note = {"trial": DRY_RUN_NOTE, "dry-run": "dry-run: 書いていない（DRY_RUN: 行に内容）",
            "apply": "KURASHIFT kurashift_re_deals に upsert して読み返した"}[mode]
    stage(run, "n08", res_word, imported=len(imported), failed=len(failed), duplicate=dup,
          from_pending=len(pending), note=note, mode=mode,
          inserted=ops["insert"], updated=ops["update"] + ops["same"], unmatched=ops["upsert"])
    run["_imported_rows"] = imported
    return imported


# ---------------------------------------------------------------- 工程08 114へ引渡し・B判定の確認


def step08_handoff(run: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    try:
        from jarvis_property_gate_lib import classify_lane
    except Exception as e:
        stage(run, "n09", "一部", reason=f"114 の振分を読めない（{type(e).__name__}）", checked=0)
        return
    lanes = {}
    bad = []
    for r in rows:
        lane = classify_lane(r)
        lanes[r["id"]] = lane.get("lane")
        if lane.get("lane") != "B" or not lane.get("orca"):
            bad.append(r["id"])
        run["would_write"].append({"step": "n09", "target": "114 物件一次判定係",
                                   "op": "--deal-id で振分 → B なら #consult にカード（松野さんの Yes まで送信しない）",
                                   "key": r["id"], "expected_lane": "B"})
    run["counts"]["b_lane"] = sum(1 for v in lanes.values() if v == "B")
    if bad:
        stage(run, "n09", "だめ", reason="A への誤振分・調査元不明（異常）", lanes=lanes, bad=bad)
    else:
        stage(run, "n09", "うまくいった", lanes=lanes, checked=len(rows),
              note="114 の判定関数を手元で当てただけ（本番の 114 には渡していない）")


# ---------------------------------------------------------------- 工程09 日次報告


def final_status(run: dict[str, Any]) -> str:
    s = run.get("stages", {})
    if s.get("n03", {}).get("result") == "だめ":
        return "失敗（稼働を判定できない）"
    n04 = s.get("n04", {})
    if n04.get("result") == "だめ":
        return "担当外" if n04.get("kind") == "担当外" else "失敗（担当を確保できない）"
    if s.get("n05", {}).get("result") == "だめ":
        return "失敗（対象を取得できない）"
    if not run.get("targets") and not s.get("n08", {}).get("imported"):
        return "正常0件"
    if s.get("n09", {}).get("result") == "だめ":
        return "異常（114 の振分）"
    if any(s.get(k, {}).get("result") == "だめ" for k in ("n07", "n08")):
        return "失敗"
    if any(s.get(k, {}).get("result") == "一部" for k in ("n06", "n07", "n08", "n09")):
        return "一部"
    return "正常"


def daily_rows(start: str, end: str) -> list[dict[str, Any]]:
    path = state_dir() / "daily_log.jsonl"
    if not path.is_file():
        return []
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    return [r for r in rows if r.get("date") and start <= r["date"] <= end]


def by_owner(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """担当者ごとの成果（成果の比較・松野さん 2026-12-06）。調べた担当（holder）で数え、担当外の日は数えない。"""
    out: dict[str, dict[str, int]] = {}
    seen_days: set[tuple[str, str]] = set()
    for r in rows:
        who = r.get("holder")
        if not who:
            continue
        o = out.setdefault(who, {"days": 0, "targets": 0, "imported": 0, "b_lane": 0, "failed": 0})
        if (who, r.get("date")) not in seen_days:
            seen_days.add((who, r.get("date")))
            o["days"] += 1
        o["targets"] += int(r.get("targets") or 0)
        o["imported"] += int(r.get("imported") or 0)
        o["b_lane"] += int(r.get("b_lane") or 0)
        o["failed"] += int(r.get("held") or 0) + int(r.get("import_failed") or 0)
    return out


def owner_lines(agg: dict[str, dict[str, int]]) -> list[str]:
    return [f"{w}: {v['days']}日・調査{v['targets']}・取込{v['imported']}・B{v['b_lane']}・失敗{v['failed']}"
            for w, v in sorted(agg.items())]


def report_text(run: dict[str, Any], status: str) -> str:
    s = run.get("stages", {})
    h = s.get("n03", {}).get("health", {})
    use = h.get("orca", {}).get("why", "—")
    mode = run.get("mode") or "trial"
    title = {"trial": "試運転", "dry-run": "dry-run"}.get(mode)
    imported_word = {"trial": "取込(試)", "dry-run": "取込(予定)"}.get(mode, "取込")
    lines = [
        "【報告】117 物件調査代行" + (f"・{title}" if title else ""),
        f"状態: {status}",
        f"担当: {run.get('claim', {}).get('holder', '—')}（予定 {run.get('planned', '—')}）",
        f"調査 {len(run.get('targets', []))}・合格 {len(run.get('passed', []))}・"
        f"{imported_word} {s.get('n08', {}).get('imported', 0)}・B {run['counts'].get('b_lane', 0)}",
        f"保留 {len(run.get('held', []))}・取込失敗 {s.get('n08', {}).get('failed', 0)}",
        f"使用量: {use}",
    ]
    if status in ("担当外",) or status.startswith(("失敗", "異常")):
        why = s.get("n04", {}).get("reason") or s.get("n05", {}).get("reason") or s.get("n09", {}).get("reason") or ""
        if why:
            lines.append(f"理由: {why}")
    d = now().date()
    week = daily_rows((d - timedelta(days=d.weekday())).isoformat(), d.isoformat())
    if week:
        lines.append("今週の担当別（記録のある分）:")
        lines += owner_lines(by_owner(week))
    lines.append({"trial": "（試運転: Slack へは投稿していない）",
                  "dry-run": "（dry-run: 何も書いていない・Slack へは投稿していない）"}.get(
        mode, "（KURASHIFT・台帳へ書き込み済み。Slack へはまだ投稿していない）"))
    return "\n".join(lines)


def step09_report(run: dict[str, Any]) -> None:
    status = final_status(run)
    run["final_status_candidate"] = status
    path = state_dir() / "reports" / f"{run['run_id']}.txt"
    if path.is_file():  # 投稿結果が不明な時の重複を防ぐ（同じ回は1回だけ）
        stage(run, "n10", "一部", note="同じ回の報告は保存済み（重複させない）")
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(report_text(run, status) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)
    run["would_write"].append({"step": "n10", "target": "Slack #report（担当変更・稼働異常は #ai-hub）",
                               "op": "日次報告を投稿", "trial_target": f"~/.jarvis_state/117/reports/{path.name}"})
    why = run.get("stages", {}).get("n04", {}).get("reason", "")
    if "#ai-hub" in why or status.startswith("失敗（稼働") or "代理" in why:
        run["would_write"].append({"step": "n10", "target": "Slack #ai-hub", "op": "担当変更・代行しない日の1行",
                                   "line": f"117 物件調査代行: {why or status}"})
    note = "保存済みだが未投稿（試運転は投稿しない）" if (run.get("mode") or "trial") == "trial" \
        else "保存済みだが未投稿（Slack 投稿は未実装）"
    stage(run, "n10", "一部", saved=True, posted=False, note=note)


# ---------------------------------------------------------------- 工程11 担当権返却・工程12 終了


def step11_release(run: dict[str, Any]) -> None:
    claim = run.get("claim")
    if not claim:
        stage(run, "n12", "うまくいった", note="担当を確保していないので返却対象なし")
        return
    with file_lock("ledger.lock") as got:
        if not got:
            stage(run, "n12", "だめ", reason="担当台帳を他の処理が使用中")
            return
        led = read_json(ledger_path(), {"active": None, "history": []})
        act = led.get("active") or {}
        if act.get("run_id") != run["run_id"]:  # 他者の担当権は解除しない
            stage(run, "n12", "一部", note="台帳の担当権は自分の回ではない（触らない）")
            return
        led["active"] = None
        led["history"].append({**act, "event": "released", "at": iso()})  # 履歴は消さない
        write_json(ledger_path(), led)
    new_claim_release(run)  # 共通の表も返す（失敗しても止めない）
    stage(run, "n12", "うまくいった", released=True)


def _daily_row(run: dict[str, Any]) -> dict[str, Any]:
    """日次ログは件数と成否だけ（物件名・所在・URL・金額を書かない）。"""
    s = run.get("stages", {})
    return {"date": run.get("date"), "run_id": run.get("run_id"), "executor": run.get("executor"),
            "holder": (run.get("claim") or {}).get("holder"), "status": run.get("final_status"),
            "targets": len(run.get("targets", [])), "passed": len(run.get("passed", [])),
            "held": len(run.get("held", [])), "imported": s.get("n08", {}).get("imported", 0),
            "import_failed": s.get("n08", {}).get("failed", 0), "b_lane": run.get("counts", {}).get("b_lane", 0)}


def step12_end(run: dict[str, Any]) -> None:
    s = run["stages"]
    checks = {"report_saved": bool(s.get("n10", {}).get("saved")) or "重複" in s.get("n10", {}).get("note", ""),
              "claim_released": s.get("n12", {}).get("result") in ("うまくいった", "一部")}
    run["final_status"] = run.pop("final_status_candidate", None) or final_status(run)
    run.pop("_imported_rows", None)
    run["next"] = {"pending_imports": len(read_json(state_dir() / "pending_imports.json", [])),
                   "held": len(run.get("held", []))}
    stage(run, "n13", "うまくいった" if all(checks.values()) else "一部", checks=checks)
    append_jsonl(state_dir() / "daily_log.jsonl", _daily_row(run))


# ---------------------------------------------------------------- 117 台帳（Supabase property_research_117_runs・回ごとに1行）


LEDGER_RESULT = {"正常": "success", "正常0件": "success", "担当外": "success", "一部": "partial"}


def ledger_result(status: str | None) -> str:
    """成功 success／部分成功 partial／失敗 failed（失敗・異常・途中停止）。"""
    return LEDGER_RESULT.get(str(status or ""), "failed")


def ledger_row(run: dict[str, Any]) -> dict[str, Any]:
    """台帳の1行。件数と成否と担当だけ（物件名・所在・URL・金額を書かない）。"""
    s = run.get("stages", {})
    n08 = s.get("n08", {})
    planned = run.get("planned")
    holder = (run.get("claim") or {}).get("holder")
    failed_reason = next((s[k].get("reason") for k in ("n03", "n04", "n05", "n08", "n09")
                          if s.get(k, {}).get("result") == "だめ" and s[k].get("reason")), None)
    reason = failed_reason or s.get("n04", {}).get("reason") or s.get("n05", {}).get("reason") \
        or s.get("n03", {}).get("note") or n08.get("reason") or s.get("n09", {}).get("reason") or ""
    return {
        "run_id": run["run_id"],
        "run_date": run.get("date"),
        "planned_owner": planned,
        "holder": holder,
        "executor": run.get("executor"),
        "is_proxy": bool(holder and planned and holder != planned),
        "trigger": run.get("trigger"),
        "targets": len(run.get("targets", [])),
        "passed": len(run.get("passed", [])),
        "held": len(run.get("held", [])),
        "imported": int(n08.get("imported", 0) or 0),
        "inserted": int(n08.get("inserted", 0) or 0),
        "updated": int(n08.get("updated", 0) or 0),
        "import_failed": int(n08.get("failed", 0) or 0),
        "b_lane": int(run.get("counts", {}).get("b_lane", 0) or 0),
        "result": ledger_result(run.get("final_status")),
        "final_status": run.get("final_status"),
        "mode": run.get("mode") or "trial",
        "reason": str(reason)[:300] or None,
        "is_test": bool(run.get("is_test")),
        "started_at": run.get("created_at"),
        "finished_at": iso(),
        "payload": {"stages": {k: v.get("result") for k, v in s.items()}},
    }


def _ledger_pending_path() -> Path:
    return state_dir() / "ledger_pending.jsonl"


def write_ledger(run: dict[str, Any]) -> None:
    """apply: 台帳へ run_id で upsert（書けなければ非公開の待ち行列に残し、次の apply で書く）。dry-run: 出すだけ。"""
    mode = run.get("mode") or "trial"
    row = ledger_row(run)
    if mode == "trial":
        run["ledger"] = {"written": False, "note": "試運転: 台帳（Supabase）には書かない"}
        return
    if mode == "dry-run":
        emit_dry_run("ledger_upsert", {"table": LEDGER_TABLE, "on_conflict": "run_id", "row": row})
        run["ledger"] = {"written": False, "note": "dry-run: 書いていない"}
        return
    path = _ledger_pending_path()
    queued = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] \
        if path.is_file() else []
    rows = [r for r in queued if r.get("run_id") != row["run_id"]] + [row]
    try:
        sb = sb_connect()
        sb.table(LEDGER_TABLE).upsert(rows, on_conflict="run_id").execute()
    except (Exception, SystemExit) as e:
        path.unlink(missing_ok=True)
        for r in rows:
            append_jsonl(path, r)
        run["ledger"] = {"written": False, "queued": len(rows), "reason": type(e).__name__}
        new_run_insert(run, row)
        return
    path.unlink(missing_ok=True)
    run["ledger"] = {"written": True, "rows": len(rows), "table": LEDGER_TABLE}
    new_run_insert(run, row)  # 共通の表にも1行（今の台帳への書込みは上のまま・失敗しても止めない）


# ---------------------------------------------------------------- 共通の表（第2段・二重書き）
# property_research_claims／runs へ追加だけの関数（claim_take／claim_release／run_insert）で書く。
# 判断（誰が担当か）は今のローカル台帳のまま。新しい表への書込みは apply の時だけで、失敗しても本処理は止めず
# 非公開のログ（new_tables.log.jsonl）に残す。物件名・所在・URL・金額・鍵は書かない。


def new_tables_log(run_id: str, op: str, **detail: Any) -> None:
    append_jsonl(state_dir() / "new_tables.log.jsonl", {"at": iso(), "run_id": run_id, "op": op, **detail})


def new_tables_rpc(run: dict[str, Any], op: str, params: dict[str, Any]) -> dict[str, Any] | None:
    """apply の回だけ RPC を呼ぶ。失敗（接続・権限・拒否）は握りつぶさずログに残し、None を返す。"""
    if (run.get("mode") or "trial") != "apply":
        return None
    try:
        res = sb_connect().rpc(op, params).execute()
        data = res.data
        if isinstance(data, list):
            data = data[0] if data else None
        if not isinstance(data, dict):
            new_tables_log(run["run_id"], op, ok=False, error="unexpected_response")
            return None
        if not data.get("ok"):
            new_tables_log(run["run_id"], op, ok=False, kind=data.get("kind"), holder=data.get("holder"))
        return data
    except (Exception, SystemExit) as e:
        new_tables_log(run["run_id"], op, ok=False, error=type(e).__name__)
        return None


def new_claim_take(run: dict[str, Any], plan: dict[str, Any], owner: str) -> None:
    ttl_min = max(1, min(1440, int(float((plan.get("provisional") or {}).get("claim_ttl_hours", 6)) * 60)))
    data = new_tables_rpc(run, "claim_take", {
        "p_agent": owner, "p_claim_date": run.get("date"), "p_slot": "main",
        "p_planned_owner": run.get("planned"), "p_run_id": run["run_id"], "p_ttl_minutes": ttl_min,
        "p_reason": "planned" if owner == run.get("planned") else "proxy",
        "p_source": "mac_117", "p_is_test": bool(run.get("is_test"))})
    if data is not None:
        run["new_claim"] = {"ok": bool(data.get("ok")), "claim_id": data.get("claim_id"), "kind": data.get("kind")}


def new_claim_release(run: dict[str, Any]) -> None:
    nc = run.get("new_claim") or {}
    if not nc.get("ok"):
        return
    data = new_tables_rpc(run, "claim_release", {"p_agent": (run.get("claim") or {}).get("holder"),
                                                 "p_run_id": run["run_id"]})
    if data is not None:
        run["new_claim"]["released"] = bool(data.get("ok"))


def new_run_insert(run: dict[str, Any], row: dict[str, Any]) -> None:
    nc = run.get("new_claim") or {}
    params = {
        "p_agent": row["executor"], "p_run_id": row["run_id"], "p_run_date": row["run_date"],
        "p_result": row["result"], "p_claim_id": nc.get("claim_id") if nc.get("ok") else None,
        "p_planned_owner": row["planned_owner"], "p_holder": row["holder"], "p_is_proxy": row["is_proxy"],
        "p_trigger": row["trigger"], "p_targets": row["targets"], "p_passed": row["passed"],
        "p_held": row["held"], "p_imported": row["imported"], "p_inserted": row["inserted"],
        "p_updated": row["updated"], "p_import_failed": row["import_failed"], "p_b_lane": row["b_lane"],
        "p_final_status": row["final_status"], "p_mode": row["mode"], "p_reason": row["reason"],
        "p_source": "mac_117", "p_is_test": row["is_test"], "p_started_at": row["started_at"],
        "p_finished_at": row["finished_at"], "p_payload": row["payload"],
        "p_deals_ref": [str(x) for x in run.get("imported_ids", []) if x] if row["mode"] == "apply" else []}
    data = new_tables_rpc(run, "run_insert", params)
    if data is not None:
        run["new_run"] = {"ok": bool(data.get("ok")), "inserted": data.get("inserted"), "kind": data.get("kind")}


def close_out(run: dict[str, Any]) -> dict[str, Any]:
    step09_report(run)
    step11_release(run)
    step12_end(run)
    write_ledger(run)
    save_run(run)
    return run


# ---------------------------------------------------------------- コマンド


def cmd_prepare(a: argparse.Namespace) -> int:
    with file_lock("run.lock") as got:
        if not got:
            print("重複起動: 別の 117 の処理が動いている（二重に処理しない）", file=sys.stderr)
            return 3
        plan = load_plan(Path(a.plan) if a.plan else WEEK_PLAN)
        run = step00_start(a.trigger, a.executor, a.mode, a.is_test)
        if run["stages"]["n01"]["result"] != "うまくいった":
            close_out(run)
            return 2
        if not step01_plan(run, plan):
            close_out(run)
            return 2
        health = judge_health(read_usage(a.usage_json, a.no_usage), plan, a.trigger, a.executor,
                              read_hawk_shift(a.no_usage, a.handoffs_json, offline=bool(a.usage_json)))
        if step02_health(run, health) != "ok" or not step03_claim(run, plan, health):
            close_out(run)
            print(report_text(run, run["final_status"]))
            return 0 if run["final_status"] == "担当外" else 1
        # 上限: trial は試運転の上限（trial_limit）、dry-run／apply は1日の上限（daily_limit）。--limit はそれより小さくだけできる
        default_cap = plan.get("trial_limit") if (run.get("mode") or "trial") == "trial" else plan.get("daily_limit", 5)
        targets = step04_select(run, plan, a.limit if a.limit is not None else default_cap)
        pending = read_json(state_dir() / "pending_imports.json", [])
        if not targets and not pending:
            close_out(run)
            print(report_text(run, run["final_status"]))
            return 0 if run["final_status"] == "正常0件" else 1
        req = state_dir() / "research" / f"{run['run_id']}.request.json"
        write_json(req, research_request(run))
        save_run(run)
        print(f"run_id: {run['run_id']}")
        print(f"対象 {len(targets)} 件。工程05 の依頼: {req}")
        print("調べ終えたら: finish --run-id RUN --research 結果.json")
        return 0


def cmd_finish(a: argparse.Namespace) -> int:
    with file_lock("run.lock") as got:
        if not got:
            print("重複起動: 別の 117 の処理が動いている（二重に処理しない）", file=sys.stderr)
            return 3
        run = load_run(a.run_id)
        if run.get("final_status"):
            print(f"この回は終わっている（{run['final_status']}）。二重に処理しない", file=sys.stderr)
            return 3
        plan = load_plan(Path(a.plan) if a.plan else WEEK_PLAN)
        if a.mode:  # 準備の時と違う段で仕上げる（例: 準備は trial、仕上げだけ dry-run で中身を確かめる）
            run["mode"] = a.mode
        if a.is_test:
            run["is_test"] = True
        if a.mode == "dry-run":  # dry-run は回を閉じない（同じ回をそのまま apply で仕上げられる）
            return finish_dry_run(run, a, plan)
        if run.get("targets"):
            if not a.research:
                print("--research が要る（工程05 の結果）", file=sys.stderr)
                return 2
            research = read_json(Path(a.research), None)
            if not isinstance(research, dict):
                print("結果ファイルを読めない", file=sys.stderr)
                return 2
            out = step05_06_ingest_and_check(run, research, plan)
            if out == "retry":
                save_run(run)
                print("不備の物件だけ工程05 へ1回戻す: " + ", ".join(short_hash(k) for k in run["retry_request"]))
                print("直した結果を同じ形で finish --research に渡す（不備の物件だけでよい）")
                return 0
            if out == "failed":
                save_run(run)
                return 2
        rows = step07_import(run) if (run.get("passed") or read_json(state_dir() / "pending_imports.json", [])) else []
        if rows:
            step08_handoff(run, rows)
        close_out(run)
        print(report_text(run, run["final_status"]))
        return 0 if run["final_status"] in ("正常", "正常0件", "一部") else 1


def finish_dry_run(run: dict[str, Any], a: argparse.Namespace, plan: dict[str, Any]) -> int:
    """工程06〜12 を書かずに通す。KURASHIFT の upsert と台帳の1行を DRY_RUN: 行に出し、回は閉じない。

    書かない物: KURASHIFT・台帳・回の記録・seen／pending・報告・担当台帳。読むのは結果ファイルと
    （環境変数がある時だけ）照合のための deals だけ。
    """
    import copy

    run = copy.deepcopy(run)
    run["mode"] = "dry-run"
    if run.get("targets"):
        if not a.research:
            print("--research が要る（工程05 の結果）", file=sys.stderr)
            return 2
        research = read_json(Path(a.research), None)
        if not isinstance(research, dict):
            print("結果ファイルを読めない", file=sys.stderr)
            return 2
        out = step05_06_ingest_and_check(run, research, plan)
        if out in ("retry", "failed"):
            print("dry-run: 点検で止まった（" + ("不備の物件あり・工程05 へ戻す" if out == "retry" else "run_id が違う") + "）")
            return 0 if out == "retry" else 2
    rows = step07_import(run) if (run.get("passed") or read_json(state_dir() / "pending_imports.json", [])) else []
    if rows:
        step08_handoff(run, rows)
    run["final_status"] = final_status(run)
    write_ledger(run)
    n08 = run.get("stages", {}).get("n08", {})
    print(f"dry-run: 状態 {run['final_status']}・取込(予定) {n08.get('imported', 0)}"
          f"（insert {n08.get('inserted', 0)}・update {n08.get('updated', 0)}・照合なし {n08.get('unmatched', 0)}）"
          f"・失敗 {n08.get('failed', 0)}・B {run.get('counts', {}).get('b_lane', 0)}")
    print("dry-run: 何も書いていない。書くなら同じ回を finish --mode apply で")
    return 0


def cmd_weekly(a: argparse.Namespace) -> int:
    """工程10（器だけ）: 保存済みの日次ログを件数で集計する。AI の比較・改善提案はまだ作っていない。"""
    end = now().date()
    start = end - timedelta(days=6)
    rows = daily_rows(start.isoformat(), end.isoformat())
    by_status: dict[str, int] = {}
    for r in rows:
        by_status[str(r.get("status"))] = by_status.get(str(r.get("status")), 0) + 1
    out = {"week": f"{start}〜{end}", "runs": len(rows), "by_status": by_status,
           "targets": sum(r.get("targets", 0) for r in rows), "imported": sum(r.get("imported", 0) for r in rows),
           "b_lane": sum(r.get("b_lane", 0) for r in rows),
           "by_owner": by_owner(rows),
           "by_owner_note": "ホーク・番頭の分は、その担当の結果を --as hawk／banto で記録した時だけ数える（S1 のログ取込は未実装）",
           "proposal": "未実施（器だけ。人とAIの比較・改善提案は第2段で作る。基準は自動で変えない）",
           "data_gaps": ["本人の Yes/No・判断理由・問合せ後評価の取り方は未確認（U12）"] if rows else ["日次ログが無い"]}
    write_json(state_dir() / "weekly" / f"{end}.json", out)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_status(a: argparse.Namespace) -> int:
    led = read_json(ledger_path(), {"active": None, "history": []})
    runs = sorted((state_dir() / "runs").glob("*.json"))[-5:] if (state_dir() / "runs").is_dir() else []
    print(json.dumps({"active_claim": led.get("active"),
                      "recent": [{k: read_json(p, {}).get(k) for k in ("run_id", "final_status")} for p in runs],
                      "pending_imports": len(read_json(state_dir() / "pending_imports.json", []))},
                     ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="117 物件調査代行係（試運転）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", help="工程00〜04")
    p.add_argument("--as", dest="executor", required=True, choices=AGENTS)
    p.add_argument("--trigger", default="manual", choices=TRIGGERS)
    p.add_argument("--limit", type=int, default=None, help="件数（1日の上限を超えない）")
    p.add_argument("--usage-json", default=None, help="ai-usage --json の保存（テスト用）")
    p.add_argument("--no-usage", action="store_true")
    p.add_argument("--handoffs-json", default=None, help="agent_handoffs の行の保存（テスト用。ホークの振り替え中かを見る）")
    p.add_argument("--plan", default=None)
    p.add_argument("--mode", default="trial", choices=MODES, help="trial（既定）／dry-run／apply")
    p.add_argument("--is-test", action="store_true", help="台帳の行に試しの印（is_test）を付ける")
    f = sub.add_parser("finish", help="工程05の結果を受けて工程06〜12")
    f.add_argument("--run-id", required=True)
    f.add_argument("--research", default=None)
    f.add_argument("--plan", default=None)
    f.add_argument("--mode", default=None, choices=MODES, help="省略時は prepare の時の段")
    f.add_argument("--is-test", action="store_true")
    sub.add_parser("weekly", help="工程10（器だけ）")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    return {"prepare": cmd_prepare, "finish": cmd_finish, "weekly": cmd_weekly, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
