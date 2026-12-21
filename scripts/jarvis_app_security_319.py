#!/usr/bin/env python3
"""319 アプリ安全点検係の試運転（dry-run だけ）。AI は呼ばない。

  python3 scripts/jarvis_app_security_319.py run --dry-run [--kind light|deep] [--target kurashift]

やること（工程番号は flow.json と同じ）:
  n02 依頼の種別（軽い／深い）を決める
  n03 対象のコードの場所と、結果の置き場（未決なら保留）を確かめる
  n04 読み取りの入り口（手元のコードは読める／000 大佐の Vercel・Supabase 読み取り入口は未確認）
  n05 構成を数える（ファイル数・API の数・依存の数など。中身・弱点は書かない）
  n06 軽い点検は作り直さない: 非公開リポの既存 GHA security-weekly の最新結果を読む（件数だけ）
  n07 深い点検は Claude Code がスキル webapp-security-review で手で行う（ここでは材料の一覧だけ）
  n08 外部点検（Nuclei）は保留（何もしない）
  n09 急ぎの候補（要対応の件数）を数える。判定は人／AI
  n10 置き場が未決なら保存しない（保留）。試運転の記録は件数だけ state へ
  n11 報告の1行を作る（送らない）
  n12〜n13 本人の判断・直しの起票はしない
  n14 判断ログの写し（agentDecisions.json）から 319 の採用済み基準を読む。読めない時は 0 件にしない
  n15 終わり方を決める（success／partial／failed）

しないこと: 送信・投稿・削除・書き込み権限の使用・依存の取得・アプリの実行・お金に触れること。
本番（--dry-run なし）は未決（U1〜U6）のため受け付けない。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
DEFAULT_STATE = Path.home() / "git-repos/.jarvis_state/319"
DECISIONS_COPY = REPO / "apps/jarvis-dashboard/data/agentDecisions.json"
PRIVATE_REPO = os.environ.get("JARVIS_319_PRIVATE_REPO", "m19mhrts83-cyber/project-GE-private")
WEEKLY_WORKFLOW = "security-weekly.yml"
WEEKLY_ARTIFACT = "security-weekly-result"
# 対象のアプリ（名前 -> 公開リポ内のディレクトリ）。security-weekly の APPS と同じ並び
TARGETS = {"kurashift": ("KURASHIFT", "apps/trade-desk")}
ACT, WARN, SKIP, OK = "要対応", "注意", "未実施", "問題なし"
# 深い点検でスキルが見る所（webapp-security-review の手順の見出しだけ。具体の弱点は書かない）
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


def now_jst() -> datetime:
    return datetime.now(JST)


def step(nid: str, status: str, note: str, **data) -> dict:
    """1工程の結果。status は ok／partial／hold／skip／manual／failed。"""
    return {"node": nid, "status": status, "note": note, **data}


# ---------------- n02 ----------------
def classify_request(kind: str) -> dict:
    if kind not in ("light", "deep"):
        return step("n02", "failed", f"種別が不明: {kind}")
    label = "軽い点検" if kind == "light" else "深い点検"
    return step("n02", "ok", f"種別={label}（手動の依頼。定時は未登録・U1）", kind=kind)


# ---------------- n03 ----------------
def check_scope(target: str, repo: Path = REPO, env=os.environ) -> dict:
    if target not in TARGETS:
        return step("n03", "failed", f"対象が登録に無い: {target}")
    name, rel = TARGETS[target]
    present = (repo / rel / "package.json").is_file()
    place = env.get("JARVIS_319_RESULT_DIR", "").strip()
    if not present:
        return step("n03", "failed", f"{name} のコードが見つからない（{rel}）", app=name, path=rel)
    if not place:
        return step("n03", "partial", f"対象={name}（{rel}）。結果の置き場は未決（U2）→ n10 は保留",
                    app=name, path=rel, result_dir=None)
    return step("n03", "ok", f"対象={name}（{rel}）。置き場は環境変数で指定あり（仮）",
                app=name, path=rel, result_dir="指定あり")


# ---------------- n04 ----------------
def check_access(code_dir: Path, env=os.environ) -> dict:
    if not code_dir.is_dir() or not os.access(code_dir, os.R_OK):
        return step("n04", "failed", "手元のコードが読めない→止める（000 大佐へ）", local_read=False)
    remote = env.get("JARVIS_319_READONLY_ENTRY", "").strip()
    note = "手元のコードは読める。Vercel・Supabase の読み取り専用の入口は未確認（000 大佐・U3）→ 使わない"
    if remote:
        note = "手元のコードは読める。読み取り専用の入口の名前あり（権限の中身は未確認・使っていない）"
    return step("n04", "partial", note, local_read=True, remote_entry="名前あり" if remote else "未確認")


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
def deep_materials(kind: str) -> dict:
    if kind != "deep":
        return step("n07", "skip", "軽い点検の回なので深い点検はしない")
    return step("n07", "manual", "深い点検は Claude Code がスキル webapp-security-review で手で行う（試運転では実行しない）",
                areas=DEEP_AREAS)


def external_check() -> dict:
    return step("n08", "hold", "外部点検（Nuclei）は保留（松野さんの共有待ち・U5）。何も実行しない")


# ---------------- n09 ----------------
def urgent_candidates(n06: dict) -> dict:
    w = n06.get("weekly")
    if not w:
        return step("n09", "partial", "週次の結果が無いので急ぎの候補を数えられない（未確認）", urgent=None)
    n = w["counts_app"][ACT]
    if n:
        return step("n09", "ok", f"急ぎの候補 {n}件（判定は人／AI。試運転では呼び出さない）", urgent=n)
    return step("n09", "ok", "急ぎの候補 0件（週次の要対応なし）", urgent=0)


# ---------------- n10 ----------------
def save_result(n03: dict, dry_run: bool) -> dict:
    if not n03.get("result_dir"):
        return step("n10", "hold", "結果の置き場が未決（U2）→ 保存せず保留。公開側へ退避しない")
    if dry_run:
        return step("n10", "skip", "置き場の指定はあるが試運転なので保存しない")
    return step("n10", "failed", "本番の保存は未実装")


# ---------------- n11 ----------------
def report_line(kind: str, n06: dict, n09: dict, overall: str) -> str:
    mark = {"success": "✅済", "partial": "🟡途中", "failed": "🔴止まった"}[overall]
    label = "軽い点検" if kind == "light" else "深い点検"
    w = n06.get("weekly")
    detail = (f"要対応{w['counts_app'][ACT]}・注意{w['counts_app'][WARN]}" if w else "週次の結果なし")
    nxt = "次:置き場を決める（U2）" if overall != "failed" else "次:止まった理由を見る"
    return (f"【319 アプリ安全点検係：アプリの弱点を深く点検して提案する】{mark}（試運転・{label}・{detail}）"
            f"｜アイテム150｜{nxt}")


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
                "判断の記録先は未決（U4）。試運転では書かない", adopted=len(ids), decision_ids=ids)


# ---------------- n15 ----------------
def finish(steps: list[dict]) -> str:
    if any(s["status"] == "failed" for s in steps):
        return "failed"
    if any(s["status"] in ("partial", "hold") for s in steps):
        return "partial"
    return "success"


def run(kind: str, target: str, *, dry_run: bool, state_dir: Path = DEFAULT_STATE,
        fetch=fetch_weekly_result, env=os.environ, repo: Path = REPO,
        decisions: Path = DECISIONS_COPY, write: bool = True) -> dict:
    run_id = now_jst().strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:8]
    steps = [step("n01", "ok", "手動の依頼で起動（定時は未登録・U1）", trigger="manual")]
    steps.append(classify_request(kind))
    n03 = check_scope(target, repo, env)
    steps.append(n03)
    if n03["status"] != "failed":
        code_dir = repo / n03["path"]
        n04 = check_access(code_dir, env)
        steps.append(n04)
        if n04["status"] != "failed":
            steps.append(inventory(code_dir))
            n06 = light_check(n03["app"], fetch, n03["path"]) if kind == "light" else step("n06", "skip", "深い点検の回")
            steps.append(n06)
            steps.append(deep_materials(kind))
            steps.append(external_check())
            n09 = urgent_candidates(n06) if kind == "light" else step("n09", "manual", "深い点検の結果を見て AI が判定")
            steps.append(n09)
            steps.append(save_result(n03, dry_run))
            steps.append(step("n12", "skip", "本人の判断は試運転では求めない"))
            steps.append(step("n13", "skip", "直しの起票はしない（点検係は直さない）"))
            steps.append(load_standards(decisions))
    overall = finish(steps)
    n06 = next((s for s in steps if s["node"] == "n06"), {})
    n09 = next((s for s in steps if s["node"] == "n09"), {})
    line = report_line(kind, n06, n09, overall)
    steps.append(step("n11", "skip", "報告の1行は作るだけ（送らない）", text=line))
    steps.append(step("n15", overall, f"終わり方={overall}"))
    order = {f"n{i:02d}": i for i in range(1, 16)}
    steps.sort(key=lambda s: order.get(s["node"], 99))
    rec = {
        "run_id": run_id, "at": now_jst().isoformat(timespec="seconds"), "mode": "dry" if dry_run else "live",
        "kind": kind, "target": target, "result": overall,
        "writes": {"slack": 0, "todoist": 0, "supabase": 0, "repo": 0},
        "report_text": line, "steps": steps,
    }
    if write:
        out = state_dir / "runs"
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{run_id}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        (state_dir / "latest.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--kind", choices=["light", "deep"], default="light")
    r.add_argument("--target", default="kurashift")
    r.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    args = ap.parse_args(argv)
    if os.environ.get("JARVIS_APP_SECURITY_319_DISABLE") == "1":
        print("停止スイッチ JARVIS_APP_SECURITY_319_DISABLE=1 → 何もしない")
        return 0
    if not args.dry_run:
        print("本番は未決（U1〜U6・松野さんの判断待ち）のため受け付けない。--dry-run で動かす", file=sys.stderr)
        return 2
    rec = run(args.kind, args.target, dry_run=True, state_dir=args.state_dir)
    for s in rec["steps"]:
        print(f"{s['node']} [{s['status']}] {s['note']}")
    print(f"result={rec['result']} run_id={rec['run_id']} writes={rec['writes']}")
    print(rec["report_text"])
    return {"success": 0, "partial": 1, "failed": 2}[rec["result"]]


if __name__ == "__main__":
    sys.exit(main())
