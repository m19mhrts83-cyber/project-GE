#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""811 ダッシュボード受け入れ係 — 本番の見張りと記録（読むだけ・AI を呼ばない）。

  python3 scripts/jarvis_dashboard_acceptance_811.py run                # 本番の回（定時 launchd が呼ぶ）
  python3 scripts/jarvis_dashboard_acceptance_811.py trial              # 本番の配備と main を突き合わせる
  python3 scripts/jarvis_dashboard_acceptance_811.py trial --no-remote  # fetch と配備の問い合わせをしない
  python3 scripts/jarvis_dashboard_acceptance_811.py trial --sample     # 架空の値で動かす（ネットに出ない）
  python3 scripts/jarvis_dashboard_acceptance_811.py status             # 直近の回の要約

見るもの（ログインしない・画面そのものは開かない）:
  (1) 本番の Jarvis ダッシュボードが配備しているコミット（GitHub の deployments を読むだけ）。
      apps/jarvis-dashboard を最後に変えた main のコミットが入っていなければ、そのコミットに Vercel が付けた
      commit status を読み、「配備の失敗（回数の上限を含む）」「配備待ち」「配備が古い」を分ける
  (2) その配備コミットの画面用データ（data/agentTeam.json・data/agentFlows/）と、
      main の正本（agents_registry.yaml・各社員の flow.json）の突き合わせ
見ないもの: 描かれた画面の数字・見た目（ログインが要る。flow.json の未決）、Supabase の投影（814 が鮮度を見る）。

守ること: 送らない・消さない・書かない（書くのは記録フォルダと git fetch の参照だけ）。--apply / --post は無い。
本番の範囲は見張りと記録まで（2026-12-31 松野さん）。n07 起票と n08 Slack #ops は入れていない（Q1〜Q6 を決めてから）。
終了コード: run は見張って記録できれば 0（食い違いは記録の status=failed）。記録できない等は 0 以外。trial は failed で 1。
読めない所は OK にせず「未確認（unknown）」にして partial にする。
814（鮮度）とは重ねない。CI の --check（PR 時に作業ツリーを比べる）は「main に入る前」、こちらは「本番に出た後」。
記録: ~/git-repos/.jarvis_state/811/（run.log・trial.log・runs/<run_id>.json・latest.json）。社員番号・件数・状態だけ。
停止: JARVIS_DASHBOARD_811_DISABLE=1（試運転の時の JARVIS_DASHBOARD_TRIAL_811_DISABLE=1 も効く）
工程番号は 811 の flow.json の n01〜n08 に合わせる。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent_stages import base_status  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
DEFAULT_STATE = Path.home() / "git-repos" / ".jarvis_state" / "811"
APP = "apps/jarvis-dashboard"
HUB = "docs/AIエージェントチーム"
REGISTRY = f"{HUB}/agents_registry.yaml"
TEAM_JSON = f"{APP}/data/agentTeam.json"
FLOWS_DIR = f"{APP}/data/agentFlows"
ENVIRONMENT = "Production – jarvis-dashboard"  # Vercel が GitHub に書く環境名（– は en dash）
CANON_REF = "origin/main"
STATUS_CONTEXT = "Vercel – jarvis-dashboard"  # Vercel がコミットに付ける status の名前（– は en dash）
DEPLOY_GRACE_MIN = 30  # main に入ってからこの分数までは「配備待ち」（仮置き）
PENDING_LIMIT_MIN = 60  # Vercel が pending のままでも、この分数を超えたら待ちにせず failed（仮置き）
DISABLE_ENVS = ("JARVIS_DASHBOARD_811_DISABLE", "JARVIS_DASHBOARD_TRIAL_811_DISABLE")
ACTORS = ("人", "AI", "プログラム", "外部サービス", "未確認")

OK, MISMATCH, UNKNOWN, FAILED = "ok", "mismatch", "unknown", "failed"


class Repo:
    """git と gh を読むだけの窓口（テストでは差し替える）。"""

    def __init__(self, root: Path = REPO):
        self.root = root

    def _run(self, *args: str, timeout: int = 60) -> Optional[str]:
        try:
            p = subprocess.run(list(args), cwd=self.root, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return p.stdout if p.returncode == 0 else None

    def fetch(self) -> bool:
        return self._run("git", "fetch", "-q", "origin", "main") is not None

    def read(self, ref: str, path: str) -> Optional[str]:
        return self._run("git", "show", f"{ref}:{path}")

    def last_commit(self, ref: str, path: str) -> Optional[tuple[str, datetime]]:
        out = (self._run("git", "log", "-1", "--format=%H %cI", ref, "--", path) or "").split()
        if len(out) != 2:
            return None
        return out[0], datetime.fromisoformat(out[1].replace("Z", "+00:00"))

    def is_ancestor(self, a: str, b: str) -> Optional[bool]:
        try:
            p = subprocess.run(["git", "merge-base", "--is-ancestor", a, b], cwd=self.root,
                               capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return {0: True, 1: False}.get(p.returncode)

    def changed_since(self, ref: str, since: datetime) -> Optional[list[str]]:
        out = self._run("git", "-c", "core.quotepath=false", "log", ref, f"--since={since.isoformat()}",
                        "--name-only", "--format=", "--", f"{APP}/data")
        return None if out is None else sorted({x for x in out.splitlines() if x})

    def production_sha(self) -> tuple[Optional[str], str]:
        """成功した本番配備のうち一番新しいコミット。GitHub を読むだけ。"""
        from urllib.parse import quote

        out = self._run("gh", "api", f"repos/{{owner}}/{{repo}}/deployments?per_page=10&environment={quote(ENVIRONMENT)}")
        if out is None:
            return None, "gh で配備の一覧が読めない"
        try:
            rows = json.loads(out)
            for row in rows:
                st = self._run("gh", "api", f"repos/{{owner}}/{{repo}}/deployments/{int(row['id'])}/statuses")
                if st is None:
                    return None, "gh で配備の状態が読めない"
                states = [s.get("state") for s in json.loads(st)]
                # 新しい配備が出ると古い物は inactive になる。success が一度でもあれば出た物
                if "success" in states:
                    return str(row["sha"]), "ok"
        except (ValueError, KeyError, TypeError):
            return None, "配備の返りが読めない"
        return None, "成功した本番配備が見つからない"

    def deploy_status(self, sha: str) -> tuple[Optional[str], str]:
        """そのコミットに Vercel が付けた status の (state, description)。GitHub を GET で読むだけ。"""
        out = self._run("gh", "api", f"repos/{{owner}}/{{repo}}/commits/{sha}/status?per_page=100")
        if out is None:
            return None, "gh で commit status が読めない"
        try:
            for s in json.loads(out)["statuses"]:
                if s["context"] == STATUS_CONTEXT:
                    return str(s["state"]), str(s.get("description") or "")
        except (ValueError, KeyError, TypeError):
            return None, "commit status の返りが読めない"
        return None, "Vercel の commit status がまだ無い"


# ---------- n02 本番の配備 ----------
def judge_undeployed(sha: str, age_min: float, state: Optional[str], desc: str) -> tuple[str, str]:
    """画面の変更が本番に出ていない時に、失敗・待ち・未確認・配備が古い を分ける。"""
    if state in ("failure", "error"):
        why = "Vercel の配備回数の上限で止まった" if "rate limited" in desc.lower() else "Vercel の配備が失敗した"
        return FAILED, f"{why}（main {sha[:9]}・Vercel の表示: {desc or '説明なし'}）"
    if state == "pending":
        if age_min <= PENDING_LIMIT_MIN:
            return UNKNOWN, f"画面の変更が配備待ち（main に入って約{age_min:.0f}分）"
        return FAILED, f"Vercel の配備が終わらない（main {sha[:9]}・pending のまま約{age_min:.0f}分）"
    if age_min > DEPLOY_GRACE_MIN:
        # status が読めなくても、本番に入っていないことは配備コミットから分かっている
        note = f"・status は未確認: {desc}" if state is None else ""
        return MISMATCH, f"画面の変更が本番に出ていない（main {sha[:9]}・約{age_min / 60:.1f}時間前{note}）"
    if state is None:
        return UNKNOWN, f"画面の変更が本番に無く、配備の状態も読めない（{desc}・main に入って約{age_min:.0f}分）"
    return UNKNOWN, f"画面の変更が配備待ち（main に入って約{age_min:.0f}分）"


def step_deploy(repo: Any, now: datetime, remote: bool) -> dict[str, Any]:
    base = {"step": "n02", "state": "executed", "deployed_sha": None, "problems": []}
    if not remote:
        return {**base, "verdict": UNKNOWN, "problems": ["配備を問い合わせない指定（--no-remote）"]}
    sha, reason = repo.production_sha()
    if not sha:
        return {**base, "verdict": UNKNOWN, "problems": [f"本番の配備コミットを読めない（{reason}）"]}
    last = repo.last_commit(CANON_REF, APP)
    contains = repo.is_ancestor(last[0], sha) if last else None
    if contains is None:
        return {**base, "deployed_sha": sha, "verdict": UNKNOWN,
                "problems": ["配備と main の前後を比べられない（コミットが手元に無い）"]}
    res = {**base, "deployed_sha": sha, "app_last_commit": last[0], "verdict": OK}
    if not contains:
        age_min = (now - last[1]).total_seconds() / 60
        state, desc = repo.deploy_status(last[0])
        verdict, problem = judge_undeployed(last[0], age_min, state, desc)
        res.update(deploy_state=state, verdict=verdict, problems=[problem])
    return res


# ---------- n03 更新差分 ----------
def step_changes(repo: Any, now: datetime) -> dict[str, Any]:
    files = repo.changed_since(CANON_REF, now - timedelta(hours=24))
    if files is None:
        return {"step": "n03", "state": "executed", "verdict": UNKNOWN, "problems": ["更新差分を読めない"], "files": []}
    return {"step": "n03", "state": "executed", "verdict": OK, "problems": [], "files": files}


# ---------- n04 突き合わせ ----------
def _load(text: Optional[str], loader: Callable[[str], Any]) -> Any:
    if text is None:
        return None
    try:
        data = loader(text)
    except Exception:  # noqa: BLE001 — 壊れていれば「読めない」
        return None
    return data if isinstance(data, dict) else None


def compare_team(registry: dict, team: dict) -> list[str]:
    reg = {str(k): v for k, v in (registry.get("agents") or {}).items()}
    shown = {str(a.get("id")): a for a in team.get("agents") or []}
    out = [f"{i}: 台帳にあるが画面の一覧に無い" for i in sorted(set(reg) - set(shown))]
    out += [f"{i}: 画面の一覧にあるが台帳に無い" for i in sorted(set(shown) - set(reg))]
    for i in sorted(set(reg) & set(shown)):
        if (reg[i].get("name") or "") != (shown[i].get("name") or ""):
            out.append(f"{i}: 名前が違う")
        if base_status(reg[i].get("status")) != shown[i].get("status"):
            out.append(f"{i}: 状態が違う（台帳 {base_status(reg[i].get('status'))}／画面 {shown[i].get('status')}）")
    return out


def _node_key(n: dict, index: int) -> tuple[int, str, str]:
    actor = str(n.get("actor") or "未確認").strip()
    return (int(n.get("number") or index), str(n.get("title") or ""), actor if actor in ACTORS else "未確認")


def compare_flow(agent_id: str, source: dict, shown: dict) -> list[str]:
    src = {str(n.get("id")): _node_key(n, i) for i, n in enumerate(source.get("nodes") or [], 1)}
    scr = {str(n.get("id")): _node_key(n, i)
           for i, n in enumerate((shown.get("flow") or {}).get("nodes") or [], 1)}
    if set(src) != set(scr):
        return [f"{agent_id}: 工程の数か ID が違う（正本 {len(src)}／画面 {len(scr)}）"]
    out = []
    for nid in sorted(src):
        diff = [w for w, a, b in zip(("番号", "名前", "主体"), src[nid], scr[nid]) if a != b]
        if diff:
            out.append(f"{agent_id}: 工程 {nid} の{'・'.join(diff)}が違う")
    return out


def step_compare(repo: Any, deployed_sha: Optional[str]) -> dict[str, Any]:
    import yaml

    screen_ref = deployed_sha or CANON_REF
    res: dict[str, Any] = {"step": "n04", "state": "executed", "screen_ref": screen_ref[:12],
                           "screen_is_deployed": bool(deployed_sha), "agents": 0, "flows": 0}
    mismatches: list[str] = []
    unread: list[str] = []
    registry = _load(repo.read(CANON_REF, REGISTRY), yaml.safe_load)
    team = _load(repo.read(screen_ref, TEAM_JSON), json.loads)
    if registry is None or team is None:
        unread.append("社員台帳か画面の一覧が読めない")
    else:
        res["agents"] = len(registry.get("agents") or {})
        mismatches += compare_team(registry, team)
        for aid, a in sorted((registry.get("agents") or {}).items(), key=lambda x: str(x[0])):
            path = f"{HUB}/{a.get('path')}/flow.json"
            text = repo.read(CANON_REF, path)
            if text is None:
                continue  # flow.json の無い社員は対象外
            source = _load(text, json.loads)
            shown = _load(repo.read(screen_ref, f"{FLOWS_DIR}/{aid}.json"), json.loads)
            if source is None:
                unread.append(f"{aid}: 正本の flow.json が読めない")
            elif shown is None:
                mismatches.append(f"{aid}: 画面の工程表が無いか読めない")
            else:
                res["flows"] += 1
                mismatches += compare_flow(str(aid), source, shown)
    if mismatches:
        verdict = MISMATCH
    elif unread or not deployed_sha:
        verdict = UNKNOWN
        if not deployed_sha:
            unread.append("配備コミットが分からないので main の画面用データと比べた（本番は未確認）")
    else:
        verdict = OK
    return {**res, "verdict": verdict, "mismatches": mismatches, "problems": mismatches + unread}


# ---------- 判定と記録 ----------
def judge(steps: list[dict[str, Any]]) -> str:
    verdicts = [s["verdict"] for s in steps if "verdict" in s]
    if MISMATCH in verdicts or FAILED in verdicts:
        return "failed"
    return "partial" if UNKNOWN in verdicts else "ok"


class SampleRepo:
    """--sample 用の架空の1社員。ネットにも git にも出ない。"""

    def __init__(self, now: datetime):
        self.now = now

    def fetch(self) -> bool:
        return True

    def production_sha(self):
        return "a" * 40, "ok(sample)"

    def deploy_status(self, sha):
        return "success", "sample"

    def last_commit(self, ref, path):
        return "b" * 40, self.now - timedelta(hours=3)

    def is_ancestor(self, a, b):
        return True

    def changed_since(self, ref, since):
        return [TEAM_JSON]

    def read(self, ref, path):
        node = {"id": "n01", "number": 1, "title": "見本の工程", "actor": "プログラム"}
        if path == REGISTRY:
            return "agents:\n  '999':\n    name: 見本係\n    status: 候補\n    path: sample\n"
        if path == TEAM_JSON:
            return json.dumps({"agents": [{"id": "999", "name": "見本係", "status": "候補"}]})
        if path.endswith("flow.json"):
            return json.dumps({"nodes": [node]})
        return json.dumps({"flow": {"nodes": [node]}})


def run_trial(repo: Any, now: datetime, env: dict[str, str], *, sample: bool = False,
              remote: bool = True, trigger: Optional[str] = None, mode: str = "dry-run") -> dict[str, Any]:
    trigger = trigger or ("手動（本番の回）" if mode == "run" else "手動（試運転・dry-run）")
    run_id = "811-" + now.strftime("%Y%m%dT%H%M%S") + ("-sample" if sample else "")
    base = {"run_id": run_id, "mode": mode, "sample": sample, "started_at": now.isoformat(),
            "writes": "記録フォルダと git fetch 以外は何も書かない／送らない"}
    steps: list[dict[str, Any]] = [{"step": "n01", "state": "executed", "trigger": trigger}]
    if any(env.get(k, "").strip() in ("1", "true", "yes") for k in DISABLE_ENVS):
        return {**base, "status": "skipped_disabled", "problems": [], "steps": steps}
    fetched = repo.fetch() if remote and not sample else True
    n02 = step_deploy(repo, now, remote or sample)
    n03 = step_changes(repo, now)
    n04 = step_compare(repo, n02["deployed_sha"])
    if not fetched:
        # 古い origin/main と比べて「合っている」と言わない
        n03 = {**n03, "verdict": UNKNOWN, "problems": n03["problems"] + ["git fetch に失敗（main が古いかもしれない）"]}
    steps += [n02, n03, n04]
    status = judge(steps)
    problems = [p for s in (n02, n03, n04) for p in s["problems"]]
    mismatches = len(n04["mismatches"]) + (1 if n02["verdict"] in (MISMATCH, FAILED) else 0)
    steps += [
        {"step": "n05", "state": "not_run", "reason": "食い違いが誤りか仕様変更かは人が見る",
         "needed": mismatches > 0},
        {"step": "n06", "state": "executed", "note": "記録フォルダに保存（点検管理アプリへの登録はしない）"},
        {"step": "n07", "state": "not_run", "reason": "課題の起票は入れていない（起票先が未決）", "would_file": mismatches},
        {"step": "n08", "state": "not_run", "reason": "Slack #ops への投稿は入れていない（いつ出すかが未決）",
         "would_post": status != "ok"},
    ]
    return {**base, "status": status, "problems": problems, "steps": steps,
            "summary": {"mismatches": mismatches, "agents": n04["agents"], "flows": n04["flows"],
                        "deployed_sha": (n02["deployed_sha"] or "")[:12], "changed_files_24h": len(n03["files"]),
                        "verdicts": {"n02": n02["verdict"], "n03": n03["verdict"], "n04": n04["verdict"]}}}


def format_summary(r: dict[str, Any]) -> str:
    kind = "本番" if r.get("mode") == "run" else "試運転 dry-run"
    head = f"【811 ダッシュボード受け入れ係（{kind}）】{r['status']}｜run {r['run_id']}"
    if r["status"] == "skipped_disabled":
        return head + "｜停止スイッチで何もしなかった"
    s = r["summary"]
    v = s["verdicts"]
    lines = [head,
             f"・本番の配備 {s['deployed_sha'] or '未確認'}｜社員 {s['agents']}・工程表 {s['flows']} を突き合わせ",
             f"・判定 配備={v['n02']}｜更新差分={v['n03']}（24時間で {s['changed_files_24h']} ファイル）｜突き合わせ={v['n04']}",
             f"・食い違い {s['mismatches']} 件｜送信0・起票0"]
    lines += [f"  - {p}" for p in r["problems"][:20]]
    if len(r["problems"]) > 20:
        lines.append(f"  - ほか {len(r['problems']) - 20} 件（runs/ の記録に全件）")
    return "\n".join(lines)


def save_run(result: dict[str, Any], state_dir: Path) -> Path:
    (state_dir / "runs").mkdir(parents=True, exist_ok=True)
    body = json.dumps(result, ensure_ascii=False, indent=2)
    p = state_dir / "runs" / f"{result['run_id']}.json"
    p.write_text(body, encoding="utf-8")
    if not result.get("sample") and result["status"] != "skipped_disabled":
        (state_dir / "latest.json").write_text(body, encoding="utf-8")
    with (state_dir / ("run.log" if result.get("mode") == "run" else "trial.log")).open("a", encoding="utf-8") as f:
        f.write(f"{result['started_at']} {format_summary(result)}\n")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="811 ダッシュボード受け入れ（読むだけ・送らない）")
    ap.add_argument("cmd", choices=("run", "trial", "status"))
    ap.add_argument("--sample", action="store_true", help="架空の値で動かす")
    ap.add_argument("--no-remote", action="store_true", help="fetch と配備の問い合わせをしない")
    ap.add_argument("--state-dir", type=Path, default=Path(os.environ.get("DASH811_STATE_DIR", DEFAULT_STATE)))
    ap.add_argument("--trigger", help="起動のきっかけ（記録に残す。定時のランナーが渡す）")
    a = ap.parse_args(argv)
    if a.cmd == "run" and (a.sample or a.no_remote):
        ap.error("run に --sample・--no-remote は付けられない（確かめは trial）")
    if a.cmd == "status":
        try:
            print(format_summary(json.loads((a.state_dir / "latest.json").read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            print("記録なし")
            return 1
        return 0
    now = datetime.now(JST)
    repo: Any = SampleRepo(now) if a.sample else Repo()
    result = run_trial(repo, now, dict(os.environ), sample=a.sample, remote=not a.no_remote,
                       mode="run" if a.cmd == "run" else "dry-run", trigger=a.trigger)
    path = save_run(result, a.state_dir)
    print(format_summary(result))
    print(f"記録: {path}", file=sys.stderr)
    # 本番の回は食い違いを見つけても「定時の失敗」にしない（知らせは未決。結果は記録の status）
    return 1 if a.cmd == "trial" and result["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
