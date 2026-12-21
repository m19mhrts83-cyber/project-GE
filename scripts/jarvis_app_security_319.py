#!/usr/bin/env python3
"""319 アプリ安全点検係。AI は呼ばない（深い点検そのものは Claude Code がスキルで行い、結果のファイルを渡す）。

  python3 scripts/jarvis_app_security_319.py run --dry-run [--kind deep|light] [--findings F.json]   # 試運転（書かない）
  python3 scripts/jarvis_app_security_319.py run --kind deep --findings F.json                       # 記録（Supabase に1行）
  python3 scripts/jarvis_app_security_319.py record-answers [--apply]                                 # 2026-12-21 の答え→owner_decisions

2026-12-21 松野さんの答え（#ai-hub・owner_decisions surface=slack・employee=319）:
  U1=A 新しい定時は作らない。軽い点検は既存の security-weekly（非公開リポ・毎週月曜）に任せ、319 は頼まれた時の深い点検
  U2=B 結果は Supabase app_security_319_runs、画面は Jarvis ダッシュボード /app-security-319
  U3=B Vercel・Supabase の中を見る読み取り専用の入口を用意する。入口が無い所は「未確認」（点検0件と扱わない）
  U4=A 判断は owner_decisions、誤検知は非公開リポ security/allowlist.yaml
  U5=A Nuclei は保留
  U6=A 深い点検をした時だけ #ai-hub に1行＋アイテム（この道具は1行を作るだけ。送らない）

工程（flow.json と同じ番号）:
  n02 種別  n03 対象  n04 入口（手元のコード／読み取り専用の入口の有無）  n05 構成を数える
  n06 軽い点検＝週次の結果を読む  n07 深い点検の結果ファイルを確かめる  n08 Nuclei 保留
  n09 急ぎの候補  n10 Supabase に1行  n11 報告の1行  n14 採用済み基準を読む  n15 終わり方

表と画面に入れるもの: 件数・種類・場所（リポ内の相対パスと行）・重さだけ。鍵の値・秘密・個人情報・本文は入れない。
しないこと: 送信・投稿・削除・書き込みのできる鍵で中を見ること・依存の取得・アプリの実行・お金。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
DEFAULT_STATE = Path.home() / "git-repos/.jarvis_state/319"
DECISIONS_COPY = REPO / "apps/jarvis-dashboard/data/agentDecisions.json"
PRIVATE_REPO = os.environ.get("JARVIS_319_PRIVATE_REPO", "m19mhrts83-cyber/project-GE-private")
WEEKLY_WORKFLOW = "security-weekly.yml"
WEEKLY_ARTIFACT = "security-weekly-result"
RUNS_TABLE = "app_security_319_runs"
DASHBOARD_URL = "https://jarvis-dashboard-amber.vercel.app/app-security-319"
# 対象のアプリ（名前 -> 公開リポ内のディレクトリ）。security-weekly の APPS と同じ並び
TARGETS = {"kurashift": ("KURASHIFT", "apps/trade-desk")}
ACT, WARN, SKIP, OK = "要対応", "注意", "未実施", "問題なし"
# 読み取り専用の入口（U3=B）。env の「名前」だけ見る。値は読まない・出さない。
# 既存の VERCEL_TOKEN・SUPABASE_ACCESS_TOKEN・service_role は書き込みもできるので、点検には使わない。
ENTRIES = {
    "Vercel の設定": "JARVIS_319_VERCEL_RO_TOKEN",
    "Supabase の表の権限": "JARVIS_319_SUPABASE_RO_DB_URL",
}
# 深い点検の指摘の種類（webapp-security-review の見る所）
CATEGORIES = ["認可", "秘密", "直接アクセス", "管理機能", "依存", "設定", "その他"]
SEVERITIES = ["high", "mid", "low"]
DEEP_AREAS = [
    "構成の把握（何が何の上で動くか）",
    "他人のデータに触れないか（認可・行の権限）",
    "秘密の扱い（値・置き場・露出）",
    "直接アクセス（認証なしで届く入口）",
    "管理機能の守り",
    "依存の既知の脆弱性の影響",
]
CODE_EXT = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".sql"}
SKIP_DIRS = {"node_modules", ".next", ".git", ".vercel", "dist", "build"}
LOCATION_RE = re.compile(r"^(?!.*://)(?!/)[A-Za-z0-9_.\-/\[\]()@]{1,200}(:\d{1,6})?$")
SECRET_RE = re.compile(r"xox[bpa]-|sk-[A-Za-z0-9]{10,}|eyJ[A-Za-z0-9_-]{20,}|sb_secret_|-----BEGIN")


def now_jst() -> datetime:
    return datetime.now(JST)


def step(nid: str, status: str, note: str, **data) -> dict:
    """1工程の結果。status は ok／partial／hold／skip／manual／failed。"""
    return {"node": nid, "status": status, "note": note, **data}


# ---------------- n02 ----------------
def classify_request(kind: str) -> dict:
    if kind not in ("light", "deep"):
        return step("n02", "failed", f"種別が不明: {kind}")
    if kind == "light":
        return step("n02", "ok", "種別=軽い点検（既存の週次の結果を読むだけ。定時は作らない・U1=A）", kind=kind)
    return step("n02", "ok", "種別=深い点検（頼まれた時だけ・U1=A）", kind=kind)


# ---------------- n03 ----------------
def check_scope(target: str, repo: Path = REPO) -> dict:
    if target not in TARGETS:
        return step("n03", "failed", f"対象が登録に無い: {target}")
    name, rel = TARGETS[target]
    if not (repo / rel / "package.json").is_file():
        return step("n03", "failed", f"{name} のコードが見つからない（{rel}）", app=name, path=rel)
    return step("n03", "ok", f"対象={name}（{rel}）。置き場は Supabase {RUNS_TABLE}（U2=B）", app=name, path=rel)


# ---------------- n04 ----------------
def check_access(code_dir: Path, env=os.environ) -> dict:
    if not code_dir.is_dir() or not os.access(code_dir, os.R_OK):
        return step("n04", "failed", "手元のコードが読めない→止める（000 大佐へ）", local_read=False, unconfirmed=[])
    missing = [area for area, var in ENTRIES.items() if not env.get(var, "").strip()]
    if missing:
        return step("n04", "partial", "手元のコードは読める。読み取り専用の入口が無い所は未確認: " + "・".join(missing),
                    local_read=True, unconfirmed=missing)
    return step("n04", "ok", "手元のコードと読み取り専用の入口（名前あり）", local_read=True, unconfirmed=[])


# ---------------- n05 ----------------
def inventory(code_dir: Path) -> dict:
    files = Counter()
    api_routes = pages = 0
    for p in code_dir.rglob("*"):
        if any(part in SKIP_DIRS for part in p.relative_to(code_dir).parts):
            continue
        if not p.is_file():
            continue
        if p.suffix in CODE_EXT:
            files[p.suffix] += 1
        if p.name.startswith("route.") and p.suffix in {".ts", ".js"}:
            api_routes += 1
        if p.name.startswith("page.") and p.suffix in {".tsx", ".jsx", ".ts", ".js"}:
            pages += 1
    deps = dev = 0
    pkg = code_dir / "package.json"
    try:
        data = json.loads(pkg.read_text(encoding="utf-8"))
        deps, dev = len(data.get("dependencies", {})), len(data.get("devDependencies", {}))
    except (OSError, ValueError):
        return step("n05", "failed", "package.json が読めない")
    env_keys = 0
    ex = code_dir / ".env.example"
    if ex.is_file():  # 値は読まない。行頭の名前の数だけ
        env_keys = sum(1 for ln in ex.read_text(encoding="utf-8").splitlines()
                       if ln.strip() and not ln.lstrip().startswith("#") and "=" in ln)
    counts = {
        "code_files": sum(files.values()), "by_ext": dict(sorted(files.items())),
        "api_routes": api_routes, "pages": pages,
        "middleware": any((code_dir / f"middleware.{e}").is_file() for e in ("ts", "js")),
        "dependencies": deps, "dev_dependencies": dev,
        "lockfile": (code_dir / "package-lock.json").is_file(),
        "env_example_keys": env_keys,
    }
    return step("n05", "ok", f"コード {counts['code_files']}・API {api_routes}・画面 {pages}・依存 {deps}+{dev}",
                counts=counts)


# ---------------- n06 ----------------
def _gh(args: list[str], timeout: int = 60) -> str:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True, timeout=timeout).stdout


def fetch_weekly_result(gh=_gh) -> dict:
    """既存の security-weekly（非公開リポ・GHA・AIなし）の最新結果を読む。読むだけ。"""
    runs = json.loads(gh(["run", "list", "-R", PRIVATE_REPO, "--workflow", WEEKLY_WORKFLOW, "-L", "5",
                          "--json", "databaseId,conclusion,createdAt,status,event"]))
    done = [r for r in runs if r.get("status") == "completed"]
    if not done:
        raise RuntimeError("no_completed_run")
    run = done[0]
    with tempfile.TemporaryDirectory() as tmp:
        gh(["run", "download", str(run["databaseId"]), "-R", PRIVATE_REPO, "-n", WEEKLY_ARTIFACT, "-D", tmp],
           timeout=120)
        result = json.loads((Path(tmp) / "result.json").read_text(encoding="utf-8"))
    return {"run": run, "result": result}


def light_check(app: str, fetch=fetch_weekly_result, path: str = "") -> dict:
    try:
        got = fetch()
    except Exception as e:  # 読めないを 0 件にしない
        return step("n06", "partial", f"既存の週次点検の結果が読めない（{type(e).__name__}）→ 未実施。0件とは扱わない",
                    weekly=None)
    res, run = got["result"], got["run"]
    counts = {lv: int(res.get("counts", {}).get(lv, 0)) for lv in (ACT, WARN, SKIP)}
    tokens = [t for t in (app, path) if t]
    mine = Counter(f.get("level") for f in res.get("findings", [])
                   if any(t in (f.get("msg", "") + f.get("key", "")) for t in tokens))
    weekly = {
        "run_id": run.get("databaseId"), "at": run.get("createdAt"), "conclusion": run.get("conclusion"),
        "counts_all": counts, "counts_app": {lv: mine.get(lv, 0) for lv in (ACT, WARN, SKIP)},
    }
    st = "ok" if run.get("conclusion") == "success" and counts[SKIP] == 0 else "partial"
    note = (f"作り直さず既存の週次点検を使用（{str(run.get('createdAt', ''))[:10]}）: "
            f"全体 要対応{counts[ACT]}・注意{counts[WARN]}・未実施{counts[SKIP]}／{app} 分 "
            f"要対応{weekly['counts_app'][ACT]}・注意{weekly['counts_app'][WARN]}")
    return step("n06", st, note, weekly=weekly)


# ---------------- n07・n08 ----------------
def validate_findings(data) -> tuple[list[dict], list[str]]:
    """深い点検の結果（Claude Code がスキルで作る JSON）を確かめ、件数・種類・場所・重さだけに絞る。

    形: {"findings":[{"category":"認可","location":"apps/trade-desk/app/x/route.ts:12","severity":"high"}],
         "unconfirmed":["Vercel の設定"]}
    """
    errors: list[str] = []
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        return [], ["findings の一覧が無い"]
    out = []
    for i, f in enumerate(data["findings"], 1):
        if not isinstance(f, dict):
            errors.append(f"{i}件目: 形が違う")
            continue
        cat, loc, sev = f.get("category"), str(f.get("location", "")), f.get("severity")
        if cat not in CATEGORIES:
            errors.append(f"{i}件目: 種類が一覧に無い")
        elif sev not in SEVERITIES:
            errors.append(f"{i}件目: 重さは high／mid／low")
        elif not LOCATION_RE.match(loc) or SECRET_RE.search(loc):
            errors.append(f"{i}件目: 場所はリポ内の相対パス（:行）だけ")
        else:
            out.append({"id": f"F{i}", "category": cat, "location": loc, "severity": sev})
    return out, errors


def deep_check(kind: str, findings_path: Path | None) -> dict:
    if kind != "deep":
        return step("n07", "skip", "軽い点検の回なので深い点検はしない", findings=None)
    if not findings_path:
        return step("n07", "manual", "深い点検は Claude Code がスキル webapp-security-review で行い、結果を --findings で渡す"
                    "（まだ渡されていない→未実施。0件とは扱わない）", findings=None, areas=DEEP_AREAS)
    try:
        data = json.loads(Path(findings_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return step("n07", "failed", f"結果のファイルが読めない（{type(e).__name__}）", findings=None)
    found, errors = validate_findings(data)
    if errors:
        return step("n07", "failed", "結果のファイルを受け付けない: " + "／".join(errors[:5]), findings=None)
    extra = [a for a in data.get("unconfirmed", []) if a in list(ENTRIES) + DEEP_AREAS]
    sev = Counter(f["severity"] for f in found)
    note = f"深い点検の指摘 {len(found)}件（高{sev['high']}・中{sev['mid']}・低{sev['low']}）"
    if extra:
        note += "。見られなかった所: " + "・".join(extra)
    return step("n07", "partial" if extra else "ok", note, findings=found, unconfirmed=extra)


def external_check() -> dict:
    return step("n08", "hold", "外部点検（Nuclei）は保留（U5=A）。何も実行しない")


# ---------------- n09 ----------------
def urgent_candidates(n06: dict, n07: dict) -> dict:
    found = n07.get("findings")
    if found is not None:
        n = sum(1 for f in found if f["severity"] == "high")
        return step("n09", "ok", f"急ぎの候補（重さ高）{n}件。急ぎかの最終判定は AI／人", urgent=n)
    w = n06.get("weekly")
    if not w:
        return step("n09", "partial", "結果が無いので急ぎの候補を数えられない（未確認）", urgent=None)
    n = w["counts_app"][ACT]
    return step("n09", "ok", f"急ぎの候補（週次の要対応）{n}件", urgent=n)


# ---------------- n10 ----------------
def record_row(rec: dict) -> dict:
    """app_security_319_runs の1行。件数・種類・場所・重さだけ（鍵の値・秘密・個人情報・本文は入れない）。"""
    by = {s["node"]: s for s in rec["steps"]}
    found = (by.get("n07") or {}).get("findings")
    sev = Counter(f["severity"] for f in (found or []))
    inv = (by.get("n05") or {}).get("counts")
    unconfirmed = sorted(set((by.get("n04") or {}).get("unconfirmed", []) + (by.get("n07") or {}).get("unconfirmed", [])))
    return {
        "run_id": rec["run_id"], "ran_at": rec["at"], "day": rec["at"][:10], "trigger": "manual",
        "kind": rec["kind"], "target": rec["target"], "status": {"success": "ok"}.get(rec["result"], rec["result"]),
        "findings_total": len(found) if found is not None else None,
        "high": sev["high"] if found is not None else None,
        "mid": sev["mid"] if found is not None else None,
        "low": sev["low"] if found is not None else None,
        "findings": found or [],
        "unconfirmed": unconfirmed,
        "weekly": (by.get("n06") or {}).get("weekly"),
        "inventory": inv,
        "head_line": rec["report_text"][:300],
    }


def connect():
    from jarvis_owner_decision_log import _load_env_file, supabase_client
    _load_env_file()
    return supabase_client()


def save_result(rec: dict, *, dry_run: bool, sb=None) -> dict:
    if dry_run:
        return step("n10", "skip", f"試運転なので {RUNS_TABLE} に書かない（行の形だけ作る）")
    try:
        sb = sb or connect()
        if sb is None:
            return step("n10", "failed", "Supabase の接続情報が無い（値は出さない）")
        sb.table(RUNS_TABLE).upsert(record_row(rec), on_conflict="run_id").execute()
    except Exception as e:  # noqa: BLE001 — 表が未作成（マイグレーション未適用）もここ
        return step("n10", "failed", f"{RUNS_TABLE} に書けない（{type(e).__name__}）")
    return step("n10", "ok", f"{RUNS_TABLE} に1行（画面 /app-security-319）")


# ---------------- n11 ----------------
def report_line(rec: dict) -> str:
    by = {s["node"]: s for s in rec["steps"]}
    mark = {"success": "✅済", "partial": "🟡途中", "failed": "🔴止まった"}[rec["result"]]
    label = "軽い点検" if rec["kind"] == "light" else "深い点検"
    found = (by.get("n07") or {}).get("findings")
    if found is not None:
        sev = Counter(f["severity"] for f in found)
        detail = f"指摘{len(found)}件・高{sev['high']}・中{sev['mid']}・低{sev['low']}"
    elif (by.get("n06") or {}).get("weekly"):
        w = by["n06"]["weekly"]["counts_app"]
        detail = f"週次 要対応{w[ACT]}・注意{w[WARN]}"
    else:
        detail = "点検の結果なし（未実施）"
    un = sorted(set((by.get("n04") or {}).get("unconfirmed", [])))
    if un:
        detail += "・未確認 " + "／".join(un)
    if rec["result"] == "failed":
        nxt = "次:止まった理由を見る"
    elif found:
        nxt = "次:松野さんが直すか選ぶ"
    elif rec["kind"] == "deep" and found is None:
        nxt = "次:深い点検の結果を渡す"
    else:
        nxt = "次:なし"
    return f"【319 アプリ安全点検係：アプリの弱点を深く点検して提案する】{mark}（{label}・{detail}）｜アイテム150｜{nxt}"


# ---------------- n14 ----------------
def load_standards(path: Path = DECISIONS_COPY) -> dict:
    """判断ログの写し（件数だけの公開コピー）から 319 の採用済み基準を数える。読めない時は 0 にしない。"""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return step("n14", "partial", f"判断ログの写しが読めない（{type(e).__name__}）→ 基準なしとは扱わない", adopted=None)
    if d.get("status") != "ok":
        return step("n14", "partial", f"判断ログの写しが読取失敗の印（{d.get('status')}）→ 基準なしとは扱わない",
                    adopted=None)
    rows = d.get("by_agent", {}).get("319", [])
    ids = [r.get("decision_id") for r in rows if isinstance(r, dict)]
    return step("n14", "ok", f"採用済み基準 {len(ids)}件（写しの読取 {d.get('read_at', '')[:10]}）。"
                "判断は owner_decisions、誤検知は security/allowlist.yaml（U4=A）。ここでは書かない", adopted=len(ids), decision_ids=ids)


# ---------------- n15 ----------------
def finish(steps: list[dict]) -> str:
    if any(s["status"] == "failed" for s in steps):
        return "failed"
    if any(s["status"] in ("partial", "hold", "manual") and s["node"] != "n08" for s in steps):
        return "partial"
    return "success"


def run(kind: str, target: str, *, dry_run: bool, state_dir: Path = DEFAULT_STATE,
        fetch=None, env=os.environ, repo: Path = REPO, decisions: Path = DECISIONS_COPY,
        findings: Path | None = None, sb=None, write: bool = True) -> dict:
    fetch = fetch or fetch_weekly_result
    run_id = now_jst().strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:8]
    steps = [step("n01", "ok", "手動の依頼で起動（新しい定時は作らない・U1=A）", trigger="manual")]
    steps.append(classify_request(kind))
    n03 = check_scope(target, repo)
    steps.append(n03)
    if n03["status"] != "failed" and steps[1]["status"] != "failed":
        code_dir = repo / n03["path"]
        n04 = check_access(code_dir, env)
        steps.append(n04)
        if n04["status"] != "failed":
            steps.append(inventory(code_dir))
            n06 = light_check(n03["app"], fetch, n03["path"])
            steps.append(n06)
            n07 = deep_check(kind, findings)
            steps.append(n07)
            steps.append(external_check())
            steps.append(urgent_candidates(n06, n07))
            steps.append(step("n12", "skip", "本人の判断（直す／見送る／次回また）は画面とアイテムで。ここでは求めない"))
            steps.append(step("n13", "skip", "直しの起票はしない（点検係は直さない）"))
            steps.append(load_standards(decisions))
    rec = {
        "run_id": run_id, "at": now_jst().isoformat(timespec="seconds"), "mode": "dry" if dry_run else "record",
        "kind": kind, "target": target, "steps": steps,
    }
    rec["result"] = finish(steps)
    rec["report_text"] = report_line(rec)
    if all(s["status"] != "failed" for s in steps[:3]) and any(s["node"] == "n05" for s in steps):
        n10 = save_result(rec, dry_run=dry_run, sb=sb)
        steps.append(n10)
        rec["result"] = finish(steps)
        rec["report_text"] = report_line(rec)
    post = kind == "deep" and not dry_run and rec["result"] != "failed"
    steps.append(step("n11", "ok" if post else "skip",
                      "深い点検の1行（#ai-hub とアイテムへは Claude Code が出す・U6=A）" if post
                      else "深い点検の記録でないので出さない（U6=A）", text=rec["report_text"]))
    steps.append(step("n15", rec["result"], f"終わり方={rec['result']}"))
    order = {f"n{i:02d}": i for i in range(1, 16)}
    steps.sort(key=lambda s: order.get(s["node"], 99))
    rec["writes"] = {"slack": 0, "todoist": 0, "repo": 0,
                     "supabase": 1 if any(s["node"] == "n10" and s["status"] == "ok" for s in steps) else 0}
    if write:
        out = state_dir / "runs"
        out.mkdir(parents=True, exist_ok=True)
        body = json.dumps(rec, ensure_ascii=False, indent=2)
        (out / f"{run_id}.json").write_text(body, encoding="utf-8")
        (state_dir / "latest.json").write_text(body, encoding="utf-8")
    return rec


# ---------------- 本人の答え（2026-12-21 #ai-hub）→ owner_decisions ----------------
ANSWER_TS = "1797854102.444469"   # 松野さんの返信（#ai-hub・スレッド 1797844801.154079）
ANSWER_AT = "2026-12-21T20:55:02+09:00"
ANSWER_TEXT = "12番はA、13番はB、14番はBですね。見えるような形まで作ってほしいです。\n\n15番はA、16番はA、17番はAでお願いします。"
# (問いの番号, flow の U, 事項, 選ばれた案＝000 の問いの文そのまま)
ANSWERS = [
    ("12", "U1", "319 新しい定時を作るか", "A 作らない。軽い点検は今の週1に任せ、この係は頼まれた時の深い点検だけ"),
    ("13", "U2", "319 結果の置き場", "B Supabase の表に置き、ダッシュボードで見る"),
    ("14", "U3", "319 Vercel・Supabase の中も見るか", "B 入口ができるまで待つ"),
    ("15", "U4", "319 直す・見送るの判断の記録", "A 今ある判断ログ（Supabase）。誤検知は今の除外リストに足す"),
    ("16", "U5", "319 外部点検 Nuclei", "A 保留のまま"),
    ("17", "U6", "319 報告の出し方", "A 深い点検をした時だけ #ai-hub に1行とアイテム"),
]


def answer_rows() -> list[dict]:
    """6つの答えを owner_decisions の行に（理由は本人が書いていないので空。AI が補わない）。"""
    from jarvis_owner_decision_log import contract_row
    rows = []
    for q, u, subject, chosen in ANSWERS:
        rows.append(contract_row(
            surface="slack", action="decision", source="owner", target_type="slack_message",
            target_id=ANSWER_TS, employee="319", subject=subject, ai_proposal=chosen,
            final_text=ANSWER_TEXT, note=None, decided_at=ANSWER_AT,
            payload={"kind": "decision", "scope": "standing", "item": "520", "question": q, "flow_u": u,
                     "channel": "ai-hub", "thread_ts": "1797844801.154079"},
            idem_key=f"319-answers-20261221:{q}",
        ))
    return rows


def record_answers(apply: bool) -> int:
    from jarvis_owner_decision_log import _load_env_file, insert_new_rows, supabase_client
    rows = answer_rows()
    _load_env_file()
    sb = supabase_client()
    if sb is None:
        print("owner_decisions: Supabase の設定が無い（値は出さない）", file=sys.stderr)
        return 2
    res = insert_new_rows(sb, rows, apply=apply)
    print(f"[{'apply' if apply else 'dry-run'}] 319 の答え {len(rows)}件・既にある {res['already']}・書いた {res['inserted']}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true", help="Supabase に書かない")
    r.add_argument("--kind", choices=["light", "deep"], default="deep")
    r.add_argument("--target", default="kurashift")
    r.add_argument("--findings", type=Path, default=None, help="深い点検の結果（件数・種類・場所・重さだけの JSON）")
    r.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    ra = sub.add_parser("record-answers", help="2026-12-21 の6つの答えを owner_decisions へ（既定は数えるだけ）")
    ra.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "record-answers":
        return record_answers(args.apply)
    if os.environ.get("JARVIS_APP_SECURITY_319_DISABLE") == "1":
        print("停止スイッチ JARVIS_APP_SECURITY_319_DISABLE=1 → 何もしない")
        return 0
    rec = run(args.kind, args.target, dry_run=args.dry_run, state_dir=args.state_dir, findings=args.findings)
    for s in rec["steps"]:
        print(f"{s['node']} [{s['status']}] {s['note']}")
    print(f"result={rec['result']} run_id={rec['run_id']} writes={rec['writes']}")
    print(rec["report_text"])
    return {"success": 0, "partial": 1, "failed": 2}[rec["result"]]


if __name__ == "__main__":
    sys.exit(main())
