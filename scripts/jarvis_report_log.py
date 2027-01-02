#!/usr/bin/env python3
"""報告ログ（見込みと実績の記録・アイテム854・ミッション003）の試作。非本番・読むだけ・AI なし。

人か AI が書くのは「見立て」「待ち」と「差異の原因・改善策・根拠」だけ。着手・完了・提示の時刻とモデルは Orca の記録から取り直す。
  書く行:   ~/.jarvis_state/report_log/entries.jsonl   （1仕事＝1行。中身は公開リポに入れない）
  取った行: ~/.jarvis_state/report_log/actuals.jsonl   （毎回作り直す。手で直さない）

共通ID: 案件＝Orca のアイテム番号、実行ID＝dispatch（ctx_…）か定時の回（automation run の id）。
  受付票の「仕事の鍵」item-NNN、判断ログ（owner_decisions）の案件、トークン KPI（ai_token_unit_*）の unit_id と同じ番号でつなぐ。

自動で取る物（取れなければ「未取得」。推測で埋めない）:
  dispatch: orca orchestration worker-show --full → 着手（dispatchedAt）・工兵の完了（completedAt）・モデル（runtime / launch.effective）
            orca bot item show → 同じ dispatch の links[].startedAt/settledAt（照合用）、着手の後に最初に needs_you になった時刻（本人へ提示）
            ~/.claude/projects/**/*.jsonl のうち dispatch の ID を含むセッション → 応答ごとのモデル（途中の切替を数える）
  automation run: orca automations runs --id → 着手（startedAt）と状態。完了の時刻は Orca に無いので「未取得」

比べる物は2つで、混ぜない（論点表 v2 の①）:
  提示 … 提示予定（due）の当初と更新を、本人が見られるようになった時刻と比べる。提示が分からなければ「未計測」（工兵の完了で代用しない）
  処理 … 分の見立て（minutes）の当初と更新を、処理の分（着手〜完了から waits を引いた分）と比べる。waits が書かれていなければ「未計測」
         （待ちが無ければ "waits": [] と書く。分の幅 [60, 90] は、幅の中なら差0、外なら近い端との差）
作業の単位は「アイテム＋最初の依頼の ts（request_ts。無ければ requested_at）」。同じスレッドでも依頼の ts が違えば別の作業。
どちらも UNIX 秒.6桁にそろえる（表の案 20270101125808_report_log_table.sql の request_ts と同じ形）。同じ依頼のやり直し（別の実行 ID）は、
最初の依頼の値を引き継いで書く（当初の見立てはそのまま、やり直しの見立ては更新になる）。
集計は、未計測を含む全件数・計測率・絶対誤差の中央値・測れた件数を出す。

使い方:
  python3 scripts/jarvis_report_log.py            # 取り直して表で見せる（actuals.jsonl も書く）
  python3 scripts/jarvis_report_log.py --check    # entries の claimed（手で書いた時刻）と Orca の値を照合。ずれたら終了コード 1
  python3 scripts/jarvis_report_log.py --summary  # 担当・モデル・作業種別ごとの見立てと実績の差
  python3 scripts/jarvis_report_log.py --dir <場所> --json
  python3 scripts/jarvis_report_log.py --write <1行の JSON>  # 本番の表へ1行（ボット用ログイン。読み返せない）
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Iterable

JST = timezone(timedelta(hours=9))
DEFAULT_DIR = Path(os.environ.get("REPORT_LOG_DIR") or Path.home() / ".jarvis_state" / "report_log")
CLAUDE_DIR = Path.home() / ".claude" / "projects"
ORCA_BIN = next((str(p) for p in [Path("/Applications/Orca.app/Contents/Resources/bin/orca")] if p.exists()), "orca")
MISSING = "未取得"
UNMEASURED = "未計測"
TOLERANCE_S = 2  # 照合で一致とみなす秒（Slack・画面の時刻は秒まで）
# 差異の原因（固定の種類。自由記述は cause_note へ）
CAUSES = {
    "none": "なし",
    "wait": "待ち（本人・他の担当）",
    "dependency": "依存（前の仕事・外部）",
    "retry": "再試行",
    "model_switch": "モデル切替",
    "scope_change": "途中で中身が変わった",
    "estimate_basis": "見立ての根拠なし",
    "capacity": "枠の不足",
    "no_estimate": "見込み無し",
    "other": "その他",
}

Runner = Callable[[list[str]], Any]


# ------------------------------------------------------------------ 時刻
def parse_ts(v: Any) -> datetime | None:
    """Orca の時刻（ms の数・'YYYY-MM-DD HH:MM:SS'（UTC）・ISO）と、entries の ISO（+09:00 付き）を読む。"""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, tz=timezone.utc)
    s = str(v).strip().replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(d: datetime | None) -> str:
    return d.astimezone(JST).isoformat(timespec="milliseconds") if d else MISSING


def secs(a: datetime | None, b: datetime | None) -> float | None:
    return (b - a).total_seconds() if a and b else None


def mmss(s: float | None) -> str:
    if s is None:
        return MISSING
    sign = "-" if s < 0 else ""
    s = round(abs(s))
    return f"{sign}{s // 60}分{s % 60:02d}秒"


# ------------------------------------------------------------------ Orca（読むだけ）
def orca_json(args: list[str]) -> Any:
    try:
        p = subprocess.run([ORCA_BIN, *args, "--json"], capture_output=True, text=True, timeout=120)
        d = json.loads(p.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None
    return d.get("result") if isinstance(d, dict) and d.get("ok") else None


def item_events(item: int, run: Runner) -> tuple[dict | None, list[dict]]:
    first = run(["bot", "item", "show", str(item)])
    if not first:
        return None, []
    events = list(first.get("events") or [])
    cur = first.get("nextCursor")
    for _ in range(50):  # ページの上限（止まらない時の保険）
        if not cur:
            break
        page = run(["bot", "item", "show", str(item), "--after", cur]) or {}
        events += page.get("events") or []
        cur = page.get("nextCursor")
    return first.get("item"), events


def project_dir_of(worktree: str | None, root: Path = CLAUDE_DIR) -> Path | None:
    """工兵の作業場所 → Claude Code のセッションの置き場（英数字以外を '-' にした名前）。"""
    if not worktree:
        return None
    path = str(worktree).split("::", 1)[-1]
    return root / "".join(ch if ch.isascii() and ch.isalnum() else "-" for ch in path)


def session_models(dispatch_id: str, since: datetime | None, until: datetime | None, proj: Path | None) -> dict[str, int] | None:
    """工兵の作業場所のセッションのうち、最初の依頼に dispatch の ID がある物だけを読み、着手〜完了の間の応答のモデルを数える。
    ほかのセッション（大佐のホームなど）に同じ ID が書かれていても数えない。見つからなければ None（未取得）。"""
    if not proj or not proj.exists():
        return None
    lo = since - timedelta(minutes=1) if since else None
    hi = until + timedelta(minutes=1) if until else None
    found: dict[str, int] = {}
    hit = False
    for f in proj.glob("*.jsonl"):
        try:
            if since and f.stat().st_mtime < since.timestamp() - 60:
                continue
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        first_user = next((ln for ln in lines if '"type":"user"' in ln.replace(" ", "")), "")
        if dispatch_id not in first_user:
            continue
        hit = True
        seen: set[str] = set()
        for ln in lines:
            try:
                o = json.loads(ln)
            except json.JSONDecodeError:
                continue
            msg = o.get("message") if isinstance(o, dict) else None
            if not isinstance(msg, dict) or not msg.get("model") or msg.get("role") not in (None, "assistant"):
                continue
            at = parse_ts(o.get("timestamp"))
            if (lo and at and at < lo) or (hi and at and at > hi):
                continue
            mid = msg.get("id") or o.get("uuid")
            if mid in seen:
                continue
            seen.add(mid)
            found[msg["model"]] = found.get(msg["model"], 0) + 1
    return found if hit else None


def request_key(entry: dict) -> str | None:
    """依頼を見分ける値。表の request_ts と同じ形（UNIX 秒.6桁）。分からなければ None。"""
    try:
        v = Decimal(str(entry.get("request_ts")))
        if v.is_finite():
            return f"{v:.6f}"
    except InvalidOperation:
        pass
    d = parse_ts(entry.get("requested_at"))
    return f"{int(d.replace(microsecond=0).timestamp())}.{d.microsecond:06d}" if d else None


def request_time(entry: dict) -> datetime | None:
    key = request_key(entry)
    return parse_ts(float(key)) if key else None


def work_key(entry: dict) -> str:
    """作業の単位。依頼の ts が分からない行は、ほかの行とまとめない。"""
    req = request_key(entry)
    return f"item-{entry.get('item')}@{req}" if req else str(entry.get("id"))


def next_request(entry: dict, entries: list[dict]) -> datetime | None:
    """同じアイテムの次の依頼の時刻。提示をそこから先の needs_you から拾わないための区切り。"""
    mine = request_time(entry)
    later = [t for e in entries if e.get("item") == entry.get("item") and work_key(e) != work_key(entry)
             for t in [request_time(e)] if t and mine and t > mine]
    return min(later, default=None)


def processing_secs(entry: dict, started: datetime | None, done: datetime | None) -> float | None:
    """着手〜完了から、書かれた待ち（waits）の重なりを引く。waits の欄が無い・読めない時は None。"""
    if "waits" not in entry or not (started and done):
        return None
    spans = []
    for w in entry.get("waits") or []:
        a, b = parse_ts(w.get("from")), parse_ts(w.get("to"))
        if not (a and b):
            return None
        spans.append((max(a, started), min(b, done)))
    total, cur = (done - started).total_seconds(), started
    for a, b in sorted(spans):
        a = max(a, cur)
        if b > a:
            total, cur = total - (b - a).total_seconds(), b
    return total


def actual_for(entry: dict, run: Runner = orca_json, models_of: Callable[..., dict | None] = session_models,
               until: datetime | None = None) -> dict:
    """entries の1行から、Orca の記録で実績を作る。取れない値は MISSING。until は同じアイテムの次の依頼の時刻。"""
    kind = (entry.get("run") or {}).get("kind")
    rid = (entry.get("run") or {}).get("id")
    item = entry.get("item")
    out: dict[str, Any] = {"id": entry.get("id"), "item": item, "run_kind": kind, "run_id": rid, "sources": []}
    started = done = shown = None
    model = effort = agent = state = None
    link_started = link_settled = None
    worktree = None
    if kind == "dispatch" and rid:
        ws = run(["orchestration", "worker-show", "--dispatch", rid, "--full"])
        if ws:
            d = ws.get("dispatch") or {}
            w = ws.get("worker") or {}
            so = w.get("startOptions") or {}
            rt = so.get("runtime") or {}
            eff = (so.get("launch") or {}).get("effective") or {}
            started, done = parse_ts(d.get("dispatchedAt")), parse_ts(d.get("completedAt"))
            model, effort = rt.get("model") or eff.get("model"), rt.get("effort") or eff.get("effort")
            agent, state = so.get("agent") or eff.get("agent"), w.get("state") or d.get("status")
            worktree = w.get("worktreeId") or so.get("resolvedWorktreeId")
            out["sources"].append(f"orca worker-show {rid}")
    elif kind == "automation_run" and rid:
        auto = (entry.get("run") or {}).get("automation_id")
        runs = run(["automations", "runs", *(["--id", auto] if auto else [])]) or {}
        r = next((x for x in runs.get("runs") or [] if x.get("id") == rid), None)
        if r:
            started, state = parse_ts(r.get("startedAt")), r.get("status")
            out["sources"].append(f"orca automations runs {rid}")
    if item is not None:
        it, events = item_events(int(item), run)
        if it:
            for ln in it.get("links") or []:
                if ln.get("kind") == "dispatch" and rid in (ln.get("ref"), ln.get("latest")):
                    link_started, link_settled = parse_ts(ln.get("startedAt")), parse_ts(ln.get("settledAt"))
            base = started or link_started
            for e in sorted(events, key=lambda e: e.get("at") or 0):
                at = parse_ts(e.get("at"))
                if base and at and at >= base and not (until and at >= until) and e.get("kind") == "status" and (e.get("data") or {}).get("to") == "needs_you":
                    shown = at
                    out["shown_event"] = e.get("id")
                    break
            out["sources"].append(f"orca bot item show {item}")
    started = started or link_started
    done = done or link_settled
    models = models_of(rid, started, done, project_dir_of(worktree)) if (kind == "dispatch" and rid) else None
    out.update({
        "started_at": iso(started),
        "worker_done_at": iso(done),
        "shown_at": iso(shown),
        "link_started_at": iso(link_started),
        "link_settled_at": iso(link_settled),
        "agent": agent or MISSING,
        "model": model or MISSING,
        "effort": effort or MISSING,
        "state": state or MISSING,
        "models_seen": models if models is not None else MISSING,
        "model_switched": (len(models) > 1) if models else MISSING,
        "worker_secs": secs(started, done),
        "processing_secs": processing_secs(entry, started, done),
        "start_to_shown_secs": secs(started, shown),
    })
    req = parse_ts(entry.get("requested_at"))
    out["request_to_shown_secs"] = secs(req, shown)
    return out


# ------------------------------------------------------------------ 差異
def variances(entry: dict, actual: dict) -> list[dict]:
    """見立てごとの差。負＝早かった・短かった。
    提示（due）: 提示の時刻 − 期限。割合は 差 ÷（見立てを出した時刻→期限）。
    処理（minutes）: 処理の分 − 見立ての分。割合は 差 ÷ 見立ての分。
    実績が無ければ差は None（ほかの時刻で代用しない）。"""
    shown, work = parse_ts(actual.get("shown_at")), actual.get("processing_secs")
    out = []
    for i, est in enumerate(entry.get("estimates") or [], 1):
        said, due, minutes = parse_ts(est.get("said_at")), parse_ts(est.get("due")), est.get("minutes")
        for kind in ("shown",) if due else ("proc",) if minutes is not None else ():
            diff = base = None
            if kind == "shown":
                diff, base = secs(due, shown), secs(said, due)
            elif work is not None:
                lo, hi = (min(minutes), max(minutes)) if isinstance(minutes, list) else (minutes, minutes)
                base = lo * 60.0 if work < lo * 60 else hi * 60.0
                diff = 0.0 if lo * 60 <= work <= hi * 60 else work - base
            pct = round(diff / base * 100) if diff is not None and base else None
            out.append({"n": i, "kind": kind, "said_at": est.get("said_at"), "due": est.get("due"), "minutes": minutes,
                        "formal_only": bool(est.get("formal_only")), "diff_secs": diff, "diff_pct": pct})
    return out


def works(pairs: Iterable[tuple[dict, dict]]) -> list[dict]:
    """行を作業の単位にまとめる。当初＝形だけでない最初の見立て、更新＝最後の見立て。
    提示は最後の回の提示、処理は全部の回の合計（1回でも分からなければ未計測）。"""
    g: dict[str, list] = defaultdict(list)
    for e, a in pairs:
        if e.get("kind") == "notification" or a.get("kind") == "notification":
            continue
        g[work_key(e)].append((e, a))
    out = []
    far = datetime.max.replace(tzinfo=timezone.utc)
    for key, rows in g.items():
        rows.sort(key=lambda r: parse_ts(r[1].get("started_at")) or far)
        ests = sorted((x for e, _ in rows for x in e.get("estimates") or []), key=lambda x: parse_ts(x.get("said_at")) or far)
        procs = [a.get("processing_secs") for _, a in rows]
        actual = {"shown_at": rows[-1][1].get("shown_at"),
                  "processing_secs": sum(procs) if all(p is not None for p in procs) else None}
        vs = [v for v in variances({"estimates": ests}, actual) if not v["formal_only"]]
        row = {"work": key, "agent": rows[0][0].get("agent_role") or rows[0][1].get("agent"),
               "model": "+".join(dict.fromkeys(str(a.get("model")) for _, a in rows)),
               "work_type": rows[0][0].get("work_type") or MISSING, "processing_secs": actual["processing_secs"]}
        for kind in ("shown", "proc"):
            mine = [v for v in vs if v["kind"] == kind]
            row[kind] = {"initial": mine[0] if mine else None, "latest": mine[-1] if len(mine) > 1 else None}
        out.append(row)
    return out


def check(entry: dict, actual: dict, tol: float = TOLERANCE_S) -> list[tuple[str, str, str, bool]]:
    """entries の claimed（手で書いた時刻）と Orca の値の照合。(欄, 書いた値, Orca の値, 一致)。"""
    rows = []
    for key, val in (entry.get("claimed") or {}).items():
        if key == "model":
            got = actual.get("model", MISSING)
            rows.append((key, str(val), str(got), str(val) == str(got)))
            continue
        a, b = parse_ts(val), parse_ts(actual.get(key))
        ok = a is not None and b is not None and abs((a - b).total_seconds()) <= tol
        rows.append((key, iso(a), iso(b), ok))
    return rows


def summary(pairs: Iterable[tuple[dict, dict]]) -> list[dict]:
    """担当・モデル・作業種別ごと。比べるのは当初の見立て。提示と処理は別々に数える。
    total は未計測を含む全件数、n は当初の見立てと実績がそろった件数。"""
    g: dict[tuple, list] = defaultdict(list)
    for w in works(pairs):
        g[(w["agent"], w["model"], w["work_type"])].append(w)
    out = []
    for k, rows in sorted(g.items(), key=lambda kv: str(kv[0])):
        row = {"agent": k[0], "model": k[1], "work_type": k[2], "total": len(rows)}
        for kind in ("shown", "proc"):
            done = [w[kind]["initial"] for w in rows if w[kind]["initial"] and w[kind]["initial"]["diff_secs"] is not None]
            pcts = [abs(v["diff_pct"]) for v in done if v["diff_pct"] is not None]
            row[kind] = {"n": len(done), "rate_pct": round(len(done) / len(rows) * 100),
                         "median_abs_secs": statistics.median(abs(v["diff_secs"]) for v in done) if done else None,
                         "median_abs_pct": statistics.median(pcts) if pcts else None}
        out.append(row)
    return out


# ------------------------------------------------------------------ 本番の表へ1行書く（ボット用ログインだけ）
ENV_FILE = Path.home() / "git-repos" / ".env.jarvis_private"


def read_env(path: Path = ENV_FILE) -> dict[str, str]:
    """設定ファイルの KEY=値。値は表示しない。"""
    out = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        k, sep, v = ln.strip().removeprefix("export ").partition("=")
        v = v.strip()
        if sep and not k.startswith("#"):
            out[k.strip()] = v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'" else v
    return out


def http_post(url: str, body: dict, headers: dict[str, str]) -> tuple[int, str]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "report-log", **headers})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def bot_headers(env: dict[str, str], post: Callable = http_post) -> dict[str, str]:
    """ボット用ログインの通行証。管理の鍵（service_role）は使わない。"""
    url = env["JARVIS_SUPABASE_URL"].rstrip("/")
    key = env.get("JARVIS_SUPABASE_ANON_KEY") or env["JARVIS_SUPABASE_PUBLISHABLE_KEY"]
    status, raw = post(url + "/auth/v1/token?grant_type=password",
                       {"email": env["JARVIS_DASHBOARD_LOGIN_EMAIL"], "password": env["JARVIS_DASHBOARD_PASSWORD"]},
                       {"apikey": key})
    if status != 200:
        raise SystemExit(f"ボット用ログインに失敗（HTTP {status}）")
    return {"apikey": key, "Authorization": "Bearer " + json.loads(raw)["access_token"]}


def write_row(row: dict, env: dict[str, str], post: Callable = http_post) -> None:
    """report_log に1行。ボット用ログインは読み返せないので return=minimal。"""
    headers = {**bot_headers(env, post), "Prefer": "return=minimal"}
    status, raw = post(env["JARVIS_SUPABASE_URL"].rstrip("/") + "/rest/v1/report_log", row, headers)
    if status != 201:
        raise SystemExit(f"書けなかった（HTTP {status}）: {raw[:200]}")


# ------------------------------------------------------------------ 入出力
def load_entries(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for n, ln in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not ln.strip():
            continue
        try:
            e = json.loads(ln)
        except json.JSONDecodeError as ex:
            raise SystemExit(f"entries.jsonl の {n} 行目が読めない: {ex}")
        for c in e.get("cause") or []:
            if c not in CAUSES:
                raise SystemExit(f"entries.jsonl の {n} 行目: 原因の種類 {c!r} は無い（{', '.join(CAUSES)}）")
        out.append(e)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="報告ログの試作（Orca から実績を取り直す・読むだけ）")
    ap.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write", type=Path, help="1行の JSON を本番の表 report_log へ書く（ボット用ログイン）")
    a = ap.parse_args(argv)
    if a.write:
        write_row(json.loads(a.write.read_text(encoding="utf-8")), read_env())
        print("1行書いた")
        return 0
    entries = load_entries(a.dir / "entries.jsonl")
    if not entries:
        print(f"{a.dir / 'entries.jsonl'} に行が無い", file=sys.stderr)
        return 2
    pairs = [(e, actual_for(e, until=next_request(e, entries))) for e in entries]
    (a.dir / "actuals.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for _, x in pairs), encoding="utf-8")
    bad = 0
    report = []
    for e, x in pairs:
        chk = check(e, x)
        bad += sum(1 for r in chk if not r[3])
        report.append({"id": e.get("id"), "actual": x, "variances": variances(e, x), "check": chk})
    if a.json:
        print(json.dumps({"rows": report, "summary": summary(pairs) if a.summary else None}, ensure_ascii=False, indent=2))
    else:
        for r in report:
            x = r["actual"]
            print(f"■ {r['id']}  モデル {x['model']}（切替 {x['model_switched']}）  状態 {x['state']}")
            print(f"  着手 {x['started_at']} → 工兵の完了 {x['worker_done_at']}（{mmss(x['worker_secs'])}）→ 提示 {x['shown_at']}（着手から {mmss(x['start_to_shown_secs'])}）")
            print(f"  処理の分 {mmss(x['processing_secs']) if x['processing_secs'] is not None else UNMEASURED}")
            for v in r["variances"]:
                tag = "（形だけの期限・数えない）" if v["formal_only"] else ""
                label = f"提示予定 {v['due']}" if v["kind"] == "shown" else f"処理の見込み {v['minutes']}分"
                diff = f"差 {mmss(v['diff_secs'])}（{v['diff_pct']}%）" if v["diff_secs"] is not None else UNMEASURED
                print(f"  見立て{v['n']} {label}: {diff}{tag}")
            if a.check:
                for k, w, g, ok in r["check"]:
                    print(f"  照合 {k}: 書いた {w} ／ Orca {g} → {'一致' if ok else 'ずれ'}")
        if a.summary:
            for s in summary(pairs):
                print(f"□ {s['agent']}｜{s['model']}｜{s['work_type']}: 全{s['total']}件")
                for kind, label in (("shown", "提示"), ("proc", "処理")):
                    m = s[kind]
                    err = f"絶対誤差の中央値 {mmss(m['median_abs_secs'])}（{m['median_abs_pct']}%）" if m["n"] else UNMEASURED
                    print(f"    {label}: {m['n']}件・計測率 {m['rate_pct']}%・{err}")
    return 1 if (a.check and bad) else 0


if __name__ == "__main__":
    sys.exit(main())
