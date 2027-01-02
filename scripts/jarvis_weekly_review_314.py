#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""314 業務品質監査 — 週次の機械チェック（AI を使わない事実収集）。

何をする物か:
  入力  main のコミット（git）／GitHub Actions の失敗と時刻ずれ（gh・読むだけ）／launchd ログの繰り返しエラー／
        scripts/tests の結果／workflow の pip 不足／同じ日に作った週次稼働・段階の提案・611 の記録
  出力  .jarvis_state/weekly_review_314/facts_YYYYMMDD.md と latest.json。--post の時だけ Slack に1通
  見つけた物は直さない。判断と修正は、この後の AI レビューが PR で行う。

使い方（リポの直下で。PyYAML の入った Python を使う）:
  PY="${JARVIS_PYTHON_MAC:-python3}"
  "$PY" scripts/jarvis_weekly_review_314.py --check      # 設定の確認だけ（通信・書き込み・送信なし）
  "$PY" scripts/jarvis_weekly_review_314.py --dry-run    # 集めて書き出す。Slack なし
  "$PY" scripts/jarvis_weekly_review_314.py --days 14 --dry-run   # 見る日数を変える（既定 7）
  set -a && source .env.jarvis_private && set +a         # --post を手で動かす時だけ（Webhook を環境変数へ）
  "$PY" scripts/jarvis_weekly_review_314.py --post       # ★Slack に出す（本番と同じ）
  引数なしは --dry-run と同じ。どちらも git fetch と gh で通信し、scripts/tests を全部動かす（数分かかる）。
  launchd ログを読んだ位置（log_offsets.json）を進めるのは --post だけ。

設定（すべて任意。名前の一覧は config/personal.example.env）:
  環境変数 → .env.jarvis_private の順に読む物
    OWNER_NAME                       「再ログインは〇〇さん」の呼び名（無ければ「オーナー」）
    JARVIS_DASHBOARD_URL             Slack に載せる画面の URL の頭（無ければ config/profile.repo.yaml の
                                     dashboard.base_url。それも無ければリンクを載せない）
  環境変数だけを見る物
    JARVIS_AGENT_ACTIVITY_LOG_ROOT   launchd ログの置き場（既定 ~/Library/Logs。週次稼働と共用）
    WEEKLY_REVIEW_314_ENV_FILE       秘密の .env の場所（runner と共用。無ければ JARVIS_PRIVATE_ENV_FILE →
                                     リポ直下 → ~/git-repos の .env.jarvis_private）。テストへ渡さない変数の名前を知るために読む
    JARVIS_WEEKLY_REVIEW_314_DISABLE 1 で何もせずに終わる
  人に渡す時に変える所: 下の DELAY_FLAG_MIN・REPEAT_FLAG（要確認にする境目）と RED_FLAG_PREFIXES（即時対応にする指摘）

秘密:
  SLACK_WEBHOOK_AI_TEAM_OPS・_HUB・_REPORT だけ。投稿する jarvis_slack_webhook_post.py が環境変数から読む。
  値はこのスクリプトでは扱わず、表示もしない。gh は `gh auth login` 済みの認証を使う。

画面（ブラウザ）:
  使わない。git・gh・ファイルだけなので、画面なし・画面ロック中でも動く（selenium_env は Python 環境の名前）。

定期実行: launchd/weekly_review_314_runner.sh（土曜 9:00。launchd ログを読むため GHA ではなく Mac）

終了コード:
  0 集計できた（集められない項目があっても「収集失敗」と書いて続ける）・停止中・--check で不足なし
  1 --check で不足あり／2 Slack に出せなかった・引数の誤り

テスト: scripts/tests/test_jarvis_weekly_review_314.py（ネット・本物の秘密なし。ほかに test_weekly_review_*.py）
正本: docs/AIエージェントチーム/300_品質・タスク運用管理室/314_業務品質監査係/CLAUDE.md
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

REPO = Path(__file__).resolve().parents[1]
OUT_DIR = REPO / ".jarvis_state" / "weekly_review_314"
# 週次稼働（jarvis_agent_weekly_activity.py）と同じ設定を使う
LOG_ROOT = Path(os.environ.get("JARVIS_AGENT_ACTIVITY_LOG_ROOT") or Path.home() / "Library" / "Logs").expanduser()
JST = timezone(timedelta(hours=9))
LOG = "📎 314 業務品質監査"

sys.path.insert(0, str(REPO / "scripts"))
from jarvis_personal_config import personal_value  # noqa: E402

# 予定より何分遅れたら「時刻ずれ」とみなすか
DELAY_FLAG_MIN = 60
# 同じエラー文が週に何回出たら「繰り返しエラー」とみなすか
REPEAT_FLAG = 5
# Traceback は大文字始まりだけ。contextlib の `self.gen.throw(typ, value, traceback)` は変数名で、
# 数えると本当の原因の行（ConnectError など）が上位から押し出される（2026-12-12: night_triage ×216）
ERROR_RE = re.compile(
    r"(?-i:Traceback)|Error|FAIL|not_in_channel|HTTP [45]\d\d|❌|soft-fail", re.I
)
# 「failed=0」「failed: なし」のような正常の集計行はエラーとみなさない。
# `"errors": []` の空の一覧も正常（2026-12-05: 取込結果の行が ×231 の誤検知）
# JSON の `"streams_failed": 0` も正常（2026-11-14: openchat_sync が毎週 ×20 前後の誤検知）
# JSON の `"error": ""`（空の理由）も正常（2027-01-02: vpoint_routine の結果の行が ×11 の誤検知）
# `fails=なし` も正常（2026-12-12: 111 夜の集計行「night_pipeline counts: … fails=なし」が ×14 の誤検知）
ZERO_COUNT_RE = re.compile(
    r"(?<![a-z])(fails?|failed|errors?)\"?\s*[=:]?\s*(0(?!\d)|なし|\[\]|\"\"(?!\"))", re.I
)
# 行頭に [ok]／[update]／✅ の印がある行は「処理できた」の記録。処理した項目の名前に fail が入っていても
# エラーではない（2026-11-21: 部長ブリッジの「· [ok] gha_workflow_fail」が ×84 の誤検知）
OK_MARK_RE = re.compile(r"^[\s·・\-*]*(\[(ok|update)\]|✅)", re.I)


QUOTED_BODY_RE = re.compile(r"^\s*本文:")


def is_error_line(ln: str) -> bool:
    """launchd ログの1行がエラーか。正常の集計行（failed=0）と [ok] 印の行、
    読んだコメントの引用（`本文:` 行。Todoist コメントの中身に failure や Error が入る）は除く。"""
    if OK_MARK_RE.match(ln) or QUOTED_BODY_RE.match(ln):
        return False
    return bool(ERROR_RE.search(ZERO_COUNT_RE.sub("", ln)))


AI_CALL_RE = re.compile(
    r"openai|anthropic|chat\.completions|find_cursor_agent|launch_cloud_agent"
    # cursor-agent は status/login（トークン更新・ログイン確認。モデルは呼ばない）と文中の言及（「cursor-agent の…」）は除く（2026-11-28 誤検知2件）
    r"|api\.x\.ai|generativelanguage|claude -p"
    r"|cursor-agent(?![\"',\s]+(?:status|login|logout|--version)\b)(?!\s*の)"
    # Gemini（聞くエンジン・議事録整形など）。2026-10-31 追加: 今週の追加が素通りしていた
    r"|geminiReply|gemini\.generate|jarvis_gemini_research|GEMINI_API_KEY"
)
# AI 呼び出しではない追加行（2026-12-12: 5 件中 4 件が誤検知）
# - コメント行（`#` `//` `*`）: 説明文に anthropic／claude -p と書いてあるだけ
# - 検出用の正規表現の定義（re.compile(…)／r"…" の行）: 秘密の走査や AI 検出の物差し
# - メールのドメイン（AI の会社の noreply など）: 許可一覧の文字列
# - 「cursor-agent に再ログイン」のような文中の言及
AI_NOT_CALL_RE = re.compile(
    r"^\s*(?:#|//|/?\*)"
    # 2026-12-26: 鍵を外す行（unset …）・docstring の `claude -p`・版の確認先の URL
    r"|^\s*unset\s|^\s*\"\"\".*`claude -p`|registry\.npmjs\.org|github\.com/anthropics/"
    r"|re\.compile\(|^\s*r[\"']"
    r"|[\"'@.]anthropic\.com[\"']"
    r"|cursor-agent\s*[ぁ-んァ-ヶ一-龠]"
    # 2027-01-02: アプリの識別子（com.openai.…）・探す関数の定義・探す名前の一覧・表示の文言・変数の説明
    r"|com\.openai\.|^\s*find_cursor_agent\(\)\s*\{|^\s*for\s+\w+\s+in\s+agent\s+cursor-agent\b"
    r"|claude -p\s*など|^\s*JARVIS_[A-Z_]+\s{2,}"
)


def is_ai_call_line(ln: str) -> bool:
    """diff の追加行（先頭の + を外したもの）が AI 呼び出しの追加か。"""
    if not AI_CALL_RE.search(ln):
        return False
    if AI_NOT_CALL_RE.search(ln) and not re.search(r"api\.anthropic\.com|claude\s+-p\s+[\"']", ln):
        return False
    return True



def _run(cmd: list[str], *, timeout: int = 120) -> str:
    r = subprocess.run(
        cmd, cwd=str(REPO), capture_output=True, text=True, timeout=timeout
    )
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])}: {r.stderr.strip()[:200]}")
    return r.stdout


# Mac のスリープ明け直後は DNS がまだ戻っていないことがある（11/07 は fetch・gh・Slack が全部失敗）。
# ネットが要る処理だけ、少し待って取り直す。
NET_RETRY_WAITS = (30, 90)
SLACK_RETRY_WAITS = (30, 120)


def with_retry(fn, waits=NET_RETRY_WAITS, *, sleep=time.sleep):
    """fn() を最大 len(waits)+1 回。最後の例外はそのまま投げる。"""
    for w in (*waits, None):
        try:
            return fn()
        except Exception:
            if w is None:
                raise
            sleep(w)
    return None


def post_slack(cmd: list[str], *, waits=SLACK_RETRY_WAITS, sleep=time.sleep, run=subprocess.run) -> bool:
    for w in (*waits, None):
        r = run(cmd, cwd=str(REPO), timeout=60)
        if r.returncode == 0:
            return True
        print(f"{LOG}: slack FAIL rc={r.returncode}", file=sys.stderr)
        if w is None:
            return False
        sleep(w)
    return False


# ---- cron（GHA は UTC）-------------------------------------------------------


def _cron_field(spec: str, value: int, lo: int, hi: int) -> bool:
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
        else:
            a = b = int(part)
        if a <= value <= b and (value - a) % step == 0:
            return True
    return False


def cron_matches(expr: str, dt: datetime) -> bool:
    mi, ho, dom, mon, dow = expr.split()
    return (
        _cron_field(mi, dt.minute, 0, 59)
        and _cron_field(ho, dt.hour, 0, 23)
        and _cron_field(dom, dt.day, 1, 31)
        and _cron_field(mon, dt.month, 1, 12)
        and _cron_field(dow, (dt.weekday() + 1) % 7, 0, 6)
    )


def schedule_delay_min(exprs: list[str], created: datetime) -> float | None:
    """created 以前で最も近い予定時刻からの遅れ（分）。24h 内に無ければ None。"""
    t = created.replace(second=0, microsecond=0)
    for i in range(24 * 60):
        cand = t - timedelta(minutes=i)
        if any(cron_matches(e, cand) for e in exprs):
            return (created - cand).total_seconds() / 60.0
    return None


def workflow_crons() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for wf in sorted((REPO / ".github" / "workflows").glob("*.yml")):
        crons = re.findall(r"cron:\s*[\"']([^\"']+)[\"']", wf.read_text(encoding="utf-8"))
        if crons:
            out[wf.name] = crons
    return out


# ---- 収集 --------------------------------------------------------------------


def collect_commits(since: datetime) -> dict[str, Any]:
    raw = _run(
        ["git", "log", "origin/main", f"--since={since.isoformat()}", "--pretty=%h %s"]
    )
    lines = [x for x in raw.splitlines() if x.strip()]
    diff = _run(
        [
            "git", "log", "origin/main", f"--since={since.isoformat()}", "-p",
            "--pretty=COMMIT %h", "--", "*.py", "*.ts", "*.yml", "*.sh",
            # 検出パターンを書いている自分自身と、モックで呼ぶだけのテストは除く
            ":!scripts/jarvis_weekly_review_314.py", ":!scripts/tests/**",
        ],
        timeout=180,
    )
    ai_adds: list[str] = []
    cur = ""
    for ln in diff.splitlines():
        if ln.startswith("COMMIT "):
            cur = ln.split()[1]
        elif ln.startswith("+") and not ln.startswith("+++") and is_ai_call_line(ln[1:]):
            ai_adds.append(f"{cur}: {ln[1:].strip()[:100]}")
    return {"count": len(lines), "subjects": lines[:60], "ai_call_adds": ai_adds[:20]}


def drop_fixed_pr_failures(
    failed: list[dict[str, Any]], passed: Callable[[str], list[dict[str, Any]]]
) -> tuple[list[dict[str, Any]], int]:
    """PR の失敗のうち、同じブランチ・同じ workflow が後の回で通った物を外す。返すのは (残り, 外した数)。

    PR のチェックは直す前に落ちるのが普通で、直してマージした後も「GHA 失敗」と出続けていた
    （12/5・12/12・12/19 の赤の先頭に出た3件とも数分後に緑・2026-12-26 アイテム589）。
    main・定時・手動の失敗は、その回の仕事が抜けたままなので外さない。
    passed(branch) は、そのブランチの成功した回。読めない時は外さずに残す。"""
    cache: dict[str, list[dict[str, Any]]] = {}
    left: list[dict[str, Any]] = []
    for r in failed:
        branch = str(r.get("headBranch") or "")
        if r.get("event") != "pull_request" or not branch:
            left.append(r)
            continue
        if branch not in cache:
            try:
                cache[branch] = passed(branch)
            except Exception as exc:
                print(f"{LOG}: {branch} の成功回を読めない（失敗は残す）: {exc}", file=sys.stderr)
                cache[branch] = []
        if not any(
            ok.get("workflowName") == r.get("workflowName")
            and ok.get("event") == "pull_request"
            and str(ok.get("createdAt") or "") > str(r.get("createdAt") or "")
            for ok in cache[branch]
        ):
            left.append(r)
    return left, len(failed) - len(left)


def _gh_runs(since: datetime, *extra: str) -> list[dict[str, Any]]:
    raw = _run(
        [
            "gh", "run", "list", "--limit", "1000",
            "--created", f">={since.date().isoformat()}",
            "--json", "workflowName,conclusion,createdAt,event,databaseId,headBranch", *extra,
        ],
        timeout=120,
    )
    return json.loads(raw or "[]")


def collect_gha(since: datetime) -> dict[str, Any]:
    # 全部まとめて新しい順に400件だと、週の終わりの1日半しか見えない（2026-12-26 は 12/24 夜からだった）。
    # 失敗と定時を別々に取れば、1週間ぶんが上限の内に収まる
    failed, fixed = drop_fixed_pr_failures(
        _gh_runs(since, "--status", "failure"),
        lambda branch: _gh_runs(since, "--status", "success", "--branch", branch),
    )
    runs = _gh_runs(since, "--event", "schedule")
    wf_paths = {
        str(w.get("name")): Path(str(w.get("path") or "")).name
        for w in json.loads(_run(["gh", "workflow", "list", "--all", "--json", "name,path"]) or "[]")
    }
    crons = workflow_crons()
    fails: Counter[str] = Counter()
    fail_ids: dict[str, int] = {}
    delays: dict[str, list[float]] = {}
    for r in failed:
        name = str(r.get("workflowName") or "")
        fails[name] += 1
        fail_ids.setdefault(name, int(r.get("databaseId") or 0))
    for r in runs:
        wf_file = wf_paths.get(str(r.get("workflowName") or ""), "")
        if wf_file in crons:
            created = datetime.fromisoformat(str(r["createdAt"]).replace("Z", "+00:00"))
            d = schedule_delay_min(crons[wf_file], created)
            if d is not None:
                delays.setdefault(wf_file, []).append(d)
    delay_rows = []
    for wf, ds in sorted(delays.items()):
        ds.sort()
        delay_rows.append(
            {"workflow": wf, "runs": len(ds), "median_min": round(ds[len(ds) // 2]), "max_min": round(ds[-1])}
        )
    return {
        "runs": len(runs),
        "failures": [
            {"workflow": k, "count": v, "sample_run_id": fail_ids.get(k)}
            for k, v in fails.most_common()
        ],
        "fixed_pr_failures": fixed,
        "schedule_delay": delay_rows,
    }


def _normalize(line: str) -> str:
    s = re.sub(r"\d{4}-\d\d-\d\d[T ][\d:.+Z-]*", "<ts>", line.strip())
    s = re.sub(r"\b[0-9a-f]{12,}\b|\b[0-9A-Za-z]{16}\b", "<id>", s)
    s = re.sub(r"\d+(\.\d+)?", "N", s)
    return s[:160]


OFFSETS_PATH = OUT_DIR / "log_offsets.json"
TAIL_BYTES = 2_000_000


def _load_offsets(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def collect_launchd_logs(
    since: datetime,
    *,
    log_root: Path | None = None,
    offsets_path: Path | None = OFFSETS_PATH,
    save_offsets: bool = False,
) -> list[dict[str, Any]]:
    """launchd ログの繰り返しエラー。

    2026-11-07: 前回の本番実行（--post）で読んだ位置を覚え、**その後に増えた分だけ**数える。
    以前は今週更新されたファイルの末尾 2MB を全部数えていたため、直した後の古い行まで
    「今週 ×494」のように載っていた。各エラー文に最後に出たファイルの時刻（last）も付ける。
    """
    root = log_root or LOG_ROOT
    rows: list[dict[str, Any]] = []
    if not root.is_dir():
        return rows
    cutoff = since.timestamp()
    offsets = _load_offsets(offsets_path) if offsets_path else {}
    new_offsets: dict[str, Any] = {}
    for d in sorted(root.glob("jarvis_*")):
        if not d.is_dir():
            continue
        counter: Counter[str] = Counter()
        last_seen: dict[str, float] = {}
        for f in d.rglob("*.log"):
            try:
                st = f.stat()
                key = str(f)
                if st.st_mtime < cutoff:
                    if key in offsets:
                        new_offsets[key] = offsets[key]
                    continue
                prev = offsets.get(key) or {}
                start = 0
                if prev.get("ino") == st.st_ino and 0 <= int(prev.get("size", 0)) <= st.st_size:
                    start = int(prev["size"])
                # 大きいログは末尾だけ（週の分には十分）
                start = max(start, st.st_size - TAIL_BYTES)
                with f.open("rb") as fh:
                    fh.seek(start)
                    text = fh.read().decode("utf-8", errors="replace")
                new_offsets[key] = {"ino": st.st_ino, "size": st.st_size}
            except OSError:
                continue
            for ln in text.splitlines():
                # Traceback／raise 行は本体のエラー行と重複するので数えない
                if re.match(r"\s*(Traceback|raise |File \")", ln):
                    continue
                if is_error_line(ln):
                    m = _normalize(ln)
                    counter[m] += 1
                    last_seen[m] = max(last_seen.get(m, 0.0), st.st_mtime)
        top = [(msg, n) for msg, n in counter.most_common(3) if n >= REPEAT_FLAG]
        if top:
            rows.append({
                "dir": d.name,
                "repeated": [
                    {
                        "msg": m,
                        "count": n,
                        "last": datetime.fromtimestamp(last_seen[m], JST).strftime("%m-%d %H:%M"),
                    }
                    for m, n in top
                ],
            })
    if save_offsets and offsets_path:
        offsets_path.parent.mkdir(parents=True, exist_ok=True)
        offsets_path.write_text(json.dumps(new_offsets, ensure_ascii=False) + "\n", encoding="utf-8")
    return rows


def private_env_files(env: Mapping[str, str]) -> list[Path]:
    """秘密の .env。場所の指定があればそれだけ、無ければリポ直下と ~/git-repos（別 worktree で動かした時の本体）。"""
    named = env.get("WEEKLY_REVIEW_314_ENV_FILE") or env.get("JARVIS_PRIVATE_ENV_FILE")
    if named:
        return [Path(named).expanduser()]
    return [REPO / ".env.jarvis_private", Path.home() / "git-repos" / ".env.jarvis_private"]


def tests_env(env: dict[str, str] | None = None, env_file: Path | None = None) -> dict[str, str]:
    """テストに渡す環境変数。runner が読み込んだ秘密の .env の変数は外す（CI と同じ条件）。
    本番の鍵が入ったままだと、「鍵が無い時」のテストが落ち、書き込むテストが本番へ届くおそれがある（2026-12-26）。"""
    env = dict(os.environ if env is None else env)
    keep = {"PATH", "HOME", "USER", "LANG", "TMPDIR", "SHELL"}
    for path in [env_file] if env_file else private_env_files(env):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for name in re.findall(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=", text, re.M):
            if name not in keep:
                env.pop(name, None)
    return env


def collect_tests() -> dict[str, Any]:
    results = []
    env = tests_env()
    for t in sorted((REPO / "scripts" / "tests").glob("test_*.py")):
        r = subprocess.run(
            [sys.executable, "-m", "unittest", str(t)],
            cwd=str(REPO), capture_output=True, text=True, timeout=300, env=env,
        )
        tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or [""]
        results.append({"file": t.name, "ok": r.returncode == 0, "tail": tail[0][:120]})
    return {"total": len(results), "failed": [x for x in results if not x["ok"]]}


def _hard_import(text: str, mod: str) -> bool:
    """mod を必ず要る形で import しているか。

    `try:` の直後の行の import（無ければ空で続ける任意の読み込み）は数えない
    （2026-12-19: pr-portability の `try: import yaml … except: return []` を依存不足と誤検知）。
    """
    lines = text.splitlines()
    pat = re.compile(rf"^\s*(import|from)\s+{re.escape(mod)}\b")
    for i, ln in enumerate(lines):
        if not pat.match(ln):
            continue
        prev = next((p.strip() for p in reversed(lines[:i]) if p.strip()), "")
        if prev == "try:":
            continue
        return True
    return False


PATHS_ITEM = re.compile(r"""^\s*-\s*(["']?)scripts/[\w./*-]+\1\s*(?:#.*)?$""", re.M)


def _import_sites(text: str) -> list[tuple[str, tuple[str, ...] | None, bool, bool]] | None:
    """import の (先頭のモジュール名, from で取る名前（import X は None）, 関数の中か, try の直後か)。

    try の直後の1文の import は、無くても続ける任意の読み込みとして印を付ける（2026-12-19）。
    構文を読めない時は None（呼ぶ側が前の正規表現の数え方に戻す）。
    """
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    out: list[tuple[str, tuple[str, ...] | None, bool, bool]] = []

    def visit(nodes: list[ast.AST], in_func: bool) -> None:
        for node in nodes:
            if isinstance(node, ast.Import):
                out.extend((a.name.split(".")[0], None, in_func, False) for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module and not node.level:
                    out.append((node.module.split(".")[0], tuple(a.name for a in node.names), in_func, False))
            elif isinstance(node, ast.Try) or type(node).__name__ == "TryStar":
                body = list(node.body)
                if body and isinstance(body[0], (ast.Import, ast.ImportFrom)):
                    n0 = len(out)
                    visit([body.pop(0)], in_func)
                    out[n0:] = [(m, names, f, True) for m, names, f, _ in out[n0:]]
                visit(body, in_func)
                visit([*node.handlers, *node.orelse, *node.finalbody], in_func)
            else:
                inner = in_func or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                visit(list(ast.iter_child_nodes(node)), inner)

    visit(list(tree.body), False)
    return out


def _constant_names(text: str) -> set[str]:
    """モジュールの直下で値を代入しただけの名前（関数・クラスでない物）。"""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    assigned: set[str] = set()
    defs: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defs.add(node.name)
        elif isinstance(node, ast.Assign):
            assigned.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            assigned.add(node.target.id)
    return assigned - defs


def _needed_pkgs(entries: list[Path]) -> set[str]:
    """workflow が呼ぶ scripts（entries）を動かすと要る pip の名前。

    たどり方（2027-01-02 アイテム589）:
      - 呼ぶ scripts と、その関数・クラスを借りる scripts は「呼ばれうる」として、関数の中の import もたどり・数える
        （318 の handoff の遅延 import・2026-12-12 todoist-cleanup-bulk、路線価の遅延 requests・2026-12-19）。
      - `from X import 定数, 定数` のように値だけを借りる X は、読み込み時（関数の外）の import だけをたどる。
        関数は呼ばれないので、その中の import は動かない。red-streaks が申込同期の runner から文言の定数だけを
        借りる道を、その先の関数の中の import yaml まで数えて「依存不足: red-streaks.yml: pyyaml」＝314 の赤にしていた。
      - try の直後の import は数えない。構文を読めないファイルは前の正規表現の数え方（全部たどる）に戻す。
    """
    pkgs = {"yaml": "pyyaml", "requests": "requests"}
    need: set[str] = set()
    done: dict[Path, bool] = {}  # path → 呼ばれうる（True）か読み込みだけ（False）か
    queue: list[tuple[Path, bool]] = [(f, True) for f in entries]
    while queue:
        f, callable_ = queue.pop(0)
        if not f.exists() or done.get(f) is True or (f in done and not callable_):
            continue
        done[f] = callable_
        text = f.read_text(errors="ignore")
        sites = _import_sites(text)
        if sites is None:  # 構文を読めない時は前と同じ正規表現で全部たどる
            for m in re.finditer(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", text, re.M):
                cand = REPO / "scripts" / f"{m.group(1)}.py"
                if cand.exists():
                    queue.append((cand, True))
            need.update(pkg for mod, pkg in pkgs.items() if _hard_import(text, mod))
            continue
        for mod, names, in_func, in_try in sites:
            if in_func and not callable_:
                continue
            if mod in pkgs and not in_try:
                need.add(pkgs[mod])
            cand = REPO / "scripts" / f"{mod}.py"
            if not cand.exists():
                continue
            only_values = bool(names) and "*" not in names and set(names) <= _constant_names(
                cand.read_text(errors="ignore"))
            queue.append((cand, not only_values))
    return need


def collect_workflow_deps() -> list[str]:
    """workflow が呼ぶ scripts の import に対して pip 導入が足りないもの。"""
    missing = []
    for wf in sorted((REPO / ".github" / "workflows").glob("*.yml")):
        s = wf.read_text(encoding="utf-8")
        # コメント行の説明（「Mac の scripts/x.py が…」）は実行しないので数えない
        s = "\n".join(ln for ln in s.splitlines() if not ln.lstrip().startswith("#"))
        # `on: … paths:` の「- scripts/x.py」は起動の条件で、実行ではないので数えない
        # （テストだけの shelf-trial-812-test を依存不足＝赤と誤検知・2026-12-28 アイテム589）
        s = PATHS_ITEM.sub("", s)
        scripts = set(re.findall(r"scripts/(\w+\.py)", s))
        if not scripts:
            continue
        need = _needed_pkgs([REPO / "scripts" / sc for sc in sorted(scripts)])
        have = set()
        if re.search(r"pyyaml|PyYAML|requirements", s):
            have.add("pyyaml")
        if re.search(r"requests|requirements", s):
            have.add("requests")
        for pkg in sorted(need - have):
            missing.append(f"{wf.name}: {pkg}")
    return missing


# ---- 出力 --------------------------------------------------------------------


# 人に渡す時に変える所: 即時対応が必要な指摘の種類はここだけで管理する。
# 過去週の GHA・ログの失敗回数は通常の点検材料。監査の収集失敗と、
# 現在再現したテスト失敗・必須依存不足は赤を維持する。
RED_FLAG_PREFIXES = ("収集失敗:", "テスト失敗:", "依存不足:")


def slack_signal(facts: dict[str, Any]) -> str:
    """314 自体の失敗・重い指摘は赤、通常の指摘の引き渡しは黄、指摘なしは緑。"""
    flags = facts.get("flags") or []
    if (facts.get("fetch_error") or facts.get("collection_errors")
            or any(isinstance(facts.get(k), dict) and facts[k].get("error")
                   for k in ("commits", "gha", "launchd", "tests", "deps_missing"))
            or any(flag.startswith(RED_FLAG_PREFIXES) for flag in flags)):
        return "red"
    return "yellow" if flags else "green"


def build_flags(facts: dict[str, Any]) -> list[str]:
    flags: list[str] = []
    for f in facts["gha"]["failures"]:
        flags.append(f"GHA 失敗: {f['workflow']} ×{f['count']}（run {f['sample_run_id']}）")
    late = [d for d in facts["gha"]["schedule_delay"] if d["median_min"] >= DELAY_FLAG_MIN]
    if late:
        worst = max(late, key=lambda d: d["median_min"])
        flags.append(
            f"時刻ずれ: {len(late)} 本が中央値 {DELAY_FLAG_MIN} 分以上遅れ"
            f"（最悪 {worst['workflow']} 中央値 {worst['median_min']} 分）"
        )
    for row in facts["launchd"]:
        # 1 系統 1 行（最多のエラー文）。全文は latest.json
        r = row["repeated"][0]
        last = f"（最後 {r['last']}）" if r.get("last") else ""
        flags.append(f"繰り返しエラー: {row['dir']} ×{r['count']}{last} — {r['msg'][:80]}")
    for t in facts["tests"]["failed"]:
        flags.append(f"テスト失敗: {t['file']} — {t['tail']}")
    for m in facts["deps_missing"]:
        flags.append(f"依存不足: {m}")
    per_commit = Counter(a.split(":", 1)[0] for a in facts["commits"]["ai_call_adds"])
    for sha, n in per_commit.items():
        flags.append(f"AI 呼び出し追加: {sha}（{n}行。常時 ON か・回数上限があるか要確認）")
    return flags


def render_md(facts: dict[str, Any]) -> str:
    c, g = facts["commits"], facts["gha"]
    lines = [
        f"# 314 週次 機械チェック {facts['date']}",
        "",
        f"対象: {facts['since']} 〜 {facts['date']}（main）",
        "",
        f"## 要確認 {len(facts['flags'])} 件",
        "",
    ]
    lines += [f"- {x}" for x in facts["flags"]] or ["- なし"]
    lines += ["", f"## コミット {c['count']} 件", ""]
    lines += [f"- {s}" for s in c["subjects"]]
    lines += ["", f"## GHA 定時の実行 {g['runs']} 件・時刻ずれ（分）", ""]
    if g.get("fixed_pr_failures"):
        lines += [f"PR のチェック失敗のうち、同じブランチの後の回で通った {g['fixed_pr_failures']} 件は要確認に入れていない", ""]
    lines += [
        f"- {d['workflow']}: 中央値 {d['median_min']} / 最大 {d['max_min']}（{d['runs']}回）"
        for d in g["schedule_delay"]
    ]
    lines += ["", f"## テスト {facts['tests']['total']} 本・失敗 {len(facts['tests']['failed'])}", ""]
    if facts.get("activity"):
        lines += ["## AI社員の週次稼働", ""] + [x for x in facts["activity"] if not x.startswith("<")] + [""]
    return "\n".join(lines) + "\n"


ACTIVITY_LATEST = REPO / ".jarvis_state" / "agent_weekly_activity" / "latest.json"
STAGE_LATEST = REPO / ".jarvis_state" / "agent_stage_review" / "latest.json"


def setting(name: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む。"""
    try:
        return personal_value(name).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        return (os.environ.get(name) or "").strip()


def dashboard_base() -> str:
    """Slack に載せる画面の URL の頭。設定が無ければ空（推測で URL を作らない）。"""
    base = setting("JARVIS_DASHBOARD_URL")
    if not base:
        try:
            import agent_profile  # PyYAML が要るので、使う時だけ読む

            base = str(agent_profile.get(agent_profile.load(), "dashboard.base_url") or "")
        except Exception as exc:  # リンクが無くても報告は出す
            print(f"{LOG}: 画面の URL を読めない（リンクなしで続行）: {type(exc).__name__}", file=sys.stderr)
    return base.strip().rstrip("/")


def dashboard_link(path: str, label: str) -> list[str]:
    base = dashboard_base()
    return [f"<{base}{path}|{label}>"] if base else []


def activity_lines(today: str, path: Path = ACTIVITY_LATEST) -> list[str]:
    """同じ日に集計した AI社員の週次稼働（scripts/jarvis_agent_weekly_activity.py）。古い・無いなら出さない"""
    try:
        rep = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if str(rep.get("until", ""))[:10] != today:
        return []
    from jarvis_agent_weekly_activity import slack_lines  # noqa: E402

    lines = slack_lines(rep) + dashboard_link("/agent-team#activity", "週次稼働を開く")
    return lines + stage_lines(today)


AI_USAGE_COPY = REPO / ".jarvis_state" / "ai_usage_weekly.json"


def cursor_fetch_flag(today: str, path: Path = AI_USAGE_COPY) -> str | None:
    """同じ日の 611 週次（scripts/jarvis_ai_usage_weekly.py）で Cursor の自動取得が失敗のままなら1行。
    取得スクリプトは失敗しても 0 で返り runner では黙るので、ここで要確認に出す"""
    try:
        rep = (json.loads(path.read_text(encoding="utf-8")).get("latest") or {})
    except (OSError, ValueError, AttributeError):
        return None
    if str(rep.get("generated_at", ""))[:10] != today or not rep.get("cursor_fetch_line"):
        return None
    cu = (rep.get("tools") or {}).get("cursor") or {}
    last = str(cu.get("auto_fetched_at") or "")[5:16].replace("-", "/").replace("T", " ") or "不明"
    return f"611 Cursor 使用量の自動取得が失敗（最後 {last}）。再ログインは{setting('OWNER_NAME') or 'オーナー'}さん"


def stray_journal_flag(vault: Path | None = None) -> str | None:
    """月フォルダの外（Vault の一番上・★Journal 直下）に日付ノートがあれば1行。数えるだけで動かさない。"""
    import jarvis_obsidian_journal_move as journal

    n = len(journal.stray_notes(journal.VAULT if vault is None else vault))
    return f"日記: 月フォルダの外に日付ノート {n} 件（デイリーノートの設定を確認）" if n else None


def stage_lines(today: str, path: Path = STAGE_LATEST) -> list[str]:
    """同じ日に作った AI社員の段階の提案（scripts/jarvis_agent_stage_review.py）"""
    try:
        rep = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if str(rep.get("generated_at", ""))[:10] != today:
        return []
    from jarvis_agent_stage_review import slack_lines as stage_slack  # noqa: E402

    out = stage_slack(rep)
    return out + (dashboard_link("/review#stage", "段階の提案を決める") if rep.get("proposals") else [])


def slack_text(facts: dict[str, Any]) -> str:
    n = len(facts["flags"])
    head = "【ops】314 業務品質監査・週次" if n else "【報告】314 業務品質監査・週次"
    body = [head, f"コミット{facts['commits']['count']}件／要確認{n}件"]
    # 赤の理由を先頭に出す。KPI「続いている赤」のカードは最初の箇条を理由として載せる
    # （12/26 はテスト失敗で赤なのに、先頭は時刻ずれだった・アイテム589）
    flags = sorted(facts["flags"], key=lambda x: not x.startswith(RED_FLAG_PREFIXES))
    body += [f"・{x[:60]}" for x in flags[:5]]
    if n > 5:
        body.append(f"・ほか{n - 5}件")
    # 🟡 は週次まとめ: 各AI社員がどれだけ機能したか（エラー以外の実働）
    act = facts.get("activity") or []
    if act:
        body += [""] + act
    body.append("判断と修正は 9:30 の Claude 点検 → PR")
    return "\n".join(body)


def slack_channel(facts: dict[str, Any]) -> str:
    """指摘ありは #ops。指摘なし（正常）は #ai-hub。稼働に 🔴 がある週だけ #report。"""
    if facts.get("flags"):
        return "ops"
    return "report" if any("🔴" in x for x in facts.get("activity") or []) else "hub"


def slack_text_short(facts: dict[str, Any]) -> str:
    """指摘なしの週は5行まで（hub は判定行なし／report は判定行が1行足される）。"""
    act = facts.get("activity") or []
    picked = [x for x in act if "🔴" in x] or act
    head = slack_text({**facts, "activity": []}).splitlines()
    return "\n".join([*head[:2], *picked[:1], head[-1]])


def _local_ok(cmd: list[str]) -> bool:
    """手元だけで終わるコマンドの成否。出力（gh の token を含む）は捨てる。"""
    try:
        return subprocess.run(
            cmd, cwd=str(REPO), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def check() -> int:
    """設定の確認だけ。通信・書き込み・送信をしない。設定の値と置き場は表示しない。"""
    bad = 0

    def row(ok: bool | None, name: str, note: str = "") -> None:
        nonlocal bad
        bad += ok is False
        mark = {True: "OK", False: "NG", None: "--"}[ok]
        print(f"{mark} {name}" + (f": {note}" if note else ""))

    ref = _local_ok(["git", "rev-parse", "--verify", "--quiet", "origin/main"])
    row(ref, "git の origin/main", "" if ref else "リポの中で git fetch origin main をする")
    if not shutil.which("gh"):
        row(False, "gh（GitHub CLI）", "PATH に無い")
    else:
        auth = _local_ok(["gh", "auth", "token"])
        row(auth, "gh（GitHub CLI）", "認証あり（有効かは通信しないと分からない）" if auth else "gh auth login をする")
    n = len(list((REPO / ".github" / "workflows").glob("*.yml")))
    row(n > 0, "workflow", f"{n} 本")
    n = len(list((REPO / "scripts" / "tests").glob("test_*.py")))
    row(n > 0, "テスト", f"{n} 本")
    try:
        import yaml  # noqa: F401

        row(True, "PyYAML")
    except ImportError:
        row(False, "PyYAML", "この Python に入っていない")
    n = len([d for d in LOG_ROOT.glob("jarvis_*") if d.is_dir()]) if LOG_ROOT.is_dir() else 0
    row(n > 0, "launchd ログの置き場", f"{n} 系統" if n else "jarvis_* のフォルダが無い（JARVIS_AGENT_ACTIVITY_LOG_ROOT で変えられる）")
    if OFFSETS_PATH.exists():
        good = bool(_load_offsets(OFFSETS_PATH))
        row(good, "前回読んだ位置", "" if good else "読めないか空。次の回は古い行まで数える")
    else:
        row(None, "前回読んだ位置", "まだ無い（最初の --post で作る）")
    row(any(p.is_file() for p in private_env_files(os.environ)) or None, "秘密の .env")
    for key in ("SLACK_WEBHOOK_AI_TEAM_OPS", "SLACK_WEBHOOK_AI_TEAM_HUB", "SLACK_WEBHOOK_AI_TEAM_REPORT"):
        if (os.environ.get(key) or "").strip():
            row(True, key, "環境変数にある")
        elif setting(key):
            row(True, key, ".env にある（手で --post する時は先に source する）")
        else:
            row(False, key, "無い（--post で使う）")
    row(bool(setting("OWNER_NAME")) or None, "OWNER_NAME", "" if setting("OWNER_NAME") else "無い（「オーナー」と書く）")
    base = dashboard_base()
    row(bool(base) or None, "画面の URL", "" if base else "無い（リンクを載せない）")
    if (os.environ.get("JARVIS_WEEKLY_REVIEW_314_DISABLE") or "").strip() in ("1", "true"):
        row(None, "停止スイッチ", "入っている（本番は何もせずに終わる）")
    print(f"{LOG}: --check 不足 {bad} 件")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--dry-run", action="store_true", help="書き出しのみ。Slack なし")
    ap.add_argument("--post", action="store_true", help="Slack（要確認あり #ops／なし #ai-hub／稼働に🔴 #report）")
    ap.add_argument("--check", action="store_true", help="設定の確認だけ（通信・書き込み・送信なし）")
    args = ap.parse_args()
    if args.check:
        if args.post or args.dry_run:
            ap.error("--check は --post・--dry-run と一緒に使えません")
        return check()

    if (os.environ.get("JARVIS_WEEKLY_REVIEW_314_DISABLE") or "").strip() in ("1", "true"):
        print(f"{LOG}: disabled")
        return 0

    now = datetime.now(JST)
    since = now - timedelta(days=args.days)
    fetch_error = ""
    try:
        with_retry(lambda: _run(["git", "fetch", "--quiet", "origin", "main"]))
    except Exception as exc:
        fetch_error = str(exc)
        print(f"{LOG}: git fetch FAIL（ローカルの origin/main で続行）: {exc}", file=sys.stderr)

    facts: dict[str, Any] = {"date": now.strftime("%Y-%m-%d"), "since": since.strftime("%Y-%m-%d")}
    for key, fn in (
        ("commits", lambda: collect_commits(since)),
        ("gha", lambda: with_retry(lambda: collect_gha(since))),
        # 読んだ位置を覚えるのは本番（--post）だけ。--dry-run は何度流しても同じ件数
        ("launchd", lambda: collect_launchd_logs(
            since, save_offsets=bool(args.post and not args.dry_run))),
        ("tests", collect_tests),
        ("deps_missing", collect_workflow_deps),
    ):
        try:
            facts[key] = fn()
        except Exception as exc:
            print(f"{LOG}: {key} FAIL: {exc}", file=sys.stderr)
            facts[key] = {"error": str(exc)}
            facts.setdefault("collection_errors", []).append(key)
    # 収集失敗も要確認に載せる
    for key in ("commits", "gha", "tests"):
        if isinstance(facts[key], dict) and "error" in facts[key]:
            facts[key] = {
                "count": 0, "subjects": [], "ai_call_adds": [], "runs": 0,
                "failures": [], "schedule_delay": [], "total": 0, "failed": [],
                "error": facts[key]["error"],
            }
    if isinstance(facts["launchd"], dict):
        facts["launchd"] = []
    if isinstance(facts["deps_missing"], dict):
        facts["deps_missing"] = []
    facts["flags"] = build_flags(facts)
    for key in facts.get("collection_errors", []):
        if key in ("launchd", "deps_missing"):
            facts["flags"].append(f"収集失敗: {key}")
    try:
        facts["activity"] = activity_lines(facts["date"])
    except Exception as exc:  # 稼働の集計が読めなくても 314 は止めない
        print(f"{LOG}: activity FAIL: {exc}", file=sys.stderr)
        facts["activity"] = []
        facts.setdefault("collection_errors", []).append("activity")
        facts["flags"].append("収集失敗: activity")
    try:
        cf = cursor_fetch_flag(facts["date"])
        if cf:
            facts["flags"].append(cf)
    except Exception as exc:  # 読めなくても 314 は止めない
        print(f"{LOG}: cursor_fetch_flag FAIL: {exc}", file=sys.stderr)
        facts.setdefault("collection_errors", []).append("cursor_fetch_flag")
        facts["flags"].append("収集失敗: cursor_fetch_flag")
    try:
        sj = stray_journal_flag()
        if sj:
            facts["flags"].append(sj)
    except Exception as exc:  # 数えられなくても 314 は止めない
        print(f"{LOG}: stray_journal_flag FAIL: {exc}", file=sys.stderr)
        facts.setdefault("collection_errors", []).append("stray_journal_flag")
        facts["flags"].append("収集失敗: stray_journal_flag")
    for key in ("commits", "gha", "tests"):
        if facts[key].get("error"):
            facts["flags"].append(f"収集失敗: {key} — {facts[key]['error'][:80]}")
    if fetch_error:
        facts["fetch_error"] = fetch_error[:200]
        facts["flags"].append(
            f"収集失敗: git fetch（手元の origin/main で集計。コミットが古い可能性） — {fetch_error[:80]}"
        )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    md = render_md(facts)
    stamp = now.strftime("%Y%m%d")
    (OUT_DIR / f"facts_{stamp}.md").write_text(md, encoding="utf-8")
    (OUT_DIR / "latest.json").write_text(
        json.dumps(facts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(md)
    print(f"{LOG}: wrote {OUT_DIR}/facts_{stamp}.md flags={len(facts['flags'])}")

    if args.post and not args.dry_run:
        ch = slack_channel(facts)
        text = slack_text(facts) if ch == "ops" else slack_text_short(facts)
        ok = post_slack(
            [
                sys.executable, str(REPO / "scripts" / "jarvis_slack_webhook_post.py"),
                "--channel", ch, "--username", "314 業務品質監査", "--agent", "314",
                "--signal", slack_signal(facts), "--text", text,
            ]
        )
        # 9:30 のレビューが「Slack に出ていない回」だと分かるように残す
        facts["slack_posted"] = ok
        (OUT_DIR / "latest.json").write_text(
            json.dumps(facts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        if not ok:
            # exit 0 で黙らない（launchctl の last exit code に残る）
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
