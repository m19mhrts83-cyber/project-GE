#!/usr/bin/env python3
"""Claude / Codex / Cursor / Antigravity の使用率を表示する（正本。`~/.local/bin/ai-usage` へコピーして使う）。

インストール: cp scripts/ai_usage_cli.py ~/.local/bin/ai-usage && chmod +x ~/.local/bin/ai-usage
--json で機械向け出力。秘密（トークン）は出力しない。

Claude と Codex は、公式 CLI の「残量を読む口」を毎回たたく（モデルは呼ばない・トークンは扱わない）:
  - Claude: `claude -p`（stream-json）に control_request の get_usage だけを送る。発言は送らない。
  - Codex: `codex app-server` の account/rateLimits/read。
  どちらも実験扱いの口なので、読めない時は手元の記録（statusLine の保存・Codex のセッション記録）に戻る。
  手元の記録は、そのエージェントを使った時にしか増えない。

読めない・古い・制限中を「None%」にしない:
  - 手元の記録が古い（STALE_MIN 分超）時は「古い（N時間前の記録）・割り振りに使えない」と理由つきで出す。
  - 使用率100%以上は「制限中（回復 ○時）」。回復時刻を過ぎた値は「回復済みのはず（値は古い）」。
"""
import datetime
import fcntl
import glob
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

STALE_MIN = 180  # これより古い値は割り振りに使わない
LIVE_REUSE_MIN = 10  # Claude の保存がこれより新しければ、読み直さない（呼びすぎない）
LIVE_TIMEOUT_SEC = 25
STATE_DIR = os.path.expanduser("~/.local/state/ai-usage")


def fmt_reset(ts):
    if not ts:
        return None
    return time.strftime("%m/%d %H:%M", time.localtime(float(ts)))


def fmt_age(age_min):
    if age_min is None:
        return "時刻不明"
    if age_min < 120:
        return f"{age_min}分前"
    if age_min < 48 * 60:
        return f"{age_min // 60}時間前"
    return f"{age_min // 1440}日前"


def window_text(label, w, now, age_min):
    """1つの枠を人が読める文字列にする。w = {used_percent, resets_at_ts}。"""
    pct, rts = w.get("used_percent"), w.get("resets_at_ts")
    if pct is None:
        return f"{label} 読めない（値なし）"
    reset = fmt_reset(rts)
    if rts and float(rts) <= now:
        return f"{label} 回復済みのはず（記録時 {pct:g}%・値は古い）"
    if pct >= 100:
        return f"{label} 制限中（回復 {reset}）"
    return f"{label} {pct:g}%（{reset} 回復）" if reset else f"{label} {pct:g}%"


RECORD_HINT = {"claude": "手元の記録は画面つきの Claude を使った時などにしか増えない",
               "codex": "手元の記録は Codex を使った時にしか増えない",
               "cursor": "直し方: ターミナルで cursor-agent login を実行し、開いたブラウザーで承認する"}


def line_text(name, windows, now, age_min, live_error=None):
    """windows = [(label, w), ...]。古ければ判断不可と明示する。live_error = 直接読めなかった理由。"""
    body = " / ".join(window_text(l, w, now, age_min) for l, w in windows)
    why = ""
    if live_error:
        hint = RECORD_HINT.get(name)
        why = f"（直接読めなかった: {live_error}" + (f"。{hint}" if hint else "") + "）"
    if age_min is not None and age_min > STALE_MIN:
        return f"{name:7} 【古い（{fmt_age(age_min)}の記録）・割り振りに使えない】 最後の値: {body}{why}"
    return f"{name:7} {body} ※{fmt_age(age_min)}の値{why}"


# ---- 公式 CLI との行単位 JSON のやり取り（残量の読み取りだけ）----
def _bin(name):
    """launchd の PATH には ~/.local/bin が無いので、そこも見る。"""
    local = os.path.expanduser(f"~/.local/bin/{name}")
    return local if os.path.exists(local) else (shutil.which(name) or name)


def _cli_env():
    """呼び出し元の ANTHROPIC_*・CLAUDE* を渡さない（本人のログインで読む。API キー課金に切り替わらないように）。"""
    env = {k: v for k, v in os.environ.items()
           if k == "CLAUDE_CONFIG_DIR" or not (k.startswith("ANTHROPIC_") or k.startswith("CLAUDE"))}
    env["DISABLE_AUTOUPDATER"] = "1"
    return env


def _json_rpc(cmd, steps, timeout=LIVE_TIMEOUT_SEC):
    """steps = [(送る dict, 返事を見分ける関数 | None)]。順に送り、返事を待つものは待つ。返事の list を返す。"""
    os.makedirs(STATE_DIR, exist_ok=True)
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         text=True, cwd=STATE_DIR, env=_cli_env())
    q = queue.Queue()

    def pump():
        for line in p.stdout:
            q.put(line)
        q.put(None)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    deadline, replies = time.time() + timeout, []
    try:
        for msg, match in steps:
            p.stdin.write(json.dumps(msg) + "\n")
            p.stdin.flush()
            while match:
                try:
                    line = q.get(timeout=max(0.01, deadline - time.time()))
                except queue.Empty:
                    raise RuntimeError(f"{timeout}秒で返事なし")
                if line is None:
                    raise RuntimeError("返事の前に CLI が終了")
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and match(d):
                    replies.append(d)
                    break
        return replies
    finally:
        try:
            p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        reader.join(timeout=2)
        if not reader.is_alive():
            p.stdout.close()


# ---- Claude: CLI の get_usage（読めない時は保存した値）----
def parse_claude_usage(resp):
    """get_usage の返事 → claude.json の rate_limits と同じ形。使わない項目（金額など）は捨てる。"""
    if not resp.get("rate_limits_available"):
        raise RuntimeError("このログインでは枠が返らない")
    rl = resp.get("rate_limits") or {}
    out = {}
    for key in ("five_hour", "seven_day"):
        w = rl.get(key) or {}
        if w.get("utilization") is not None:
            out[key] = {"used_percentage": w["utilization"], "resets_at": _parse_ts(w.get("resets_at") or "")}
    if "seven_day" not in out:
        raise RuntimeError("返事に週枠がない（形が変わった可能性）")
    scoped = [x for x in rl.get("limits") or [] if isinstance(x, dict) and x.get("kind") == "weekly_scoped"]
    for i, x in enumerate(scoped):
        if x.get("percent") is None:
            continue
        label = (((x.get("scope") or {}).get("model")) or {}).get("display_name") or "モデル別"
        out["seven_day_model" if i == 0 else f"seven_day_model_{i + 1}"] = {
            "used_percentage": x["percent"], "label": label, "resets_at": _parse_ts(x.get("resets_at") or "")}
    return out


def fetch_claude_live():
    """発言を送らず control_request だけを送るので、モデルは呼ばれない。設定・フック・MCP・会話の保存は切る。"""
    cmd = [_bin("claude"), "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
           "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "", "--tools", ""]
    msg = {"type": "control_request", "request_id": "usage",
           "request": {"subtype": "get_usage", "skip_behaviors": True}}
    r = _json_rpc(cmd, [(msg, lambda d: d.get("type") == "control_response")])[0].get("response") or {}
    if r.get("subtype") != "success":
        raise RuntimeError(str(r.get("error") or r.get("subtype"))[:80])
    return parse_claude_usage(r.get("response") or {})


def _save_claude(rate_limits, now, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"saved_at": int(now), "source": "cli_get_usage", "rate_limits": rate_limits}, fh,
                  ensure_ascii=False)
    os.replace(tmp, path)


def _short_error(e):
    return f"{type(e).__name__}: {e}"[:120]


def read_claude(now, path=None, live=None):
    """live（fetch_claude_live）を渡すと、保存が古い時に読み直して保存する。失敗したら保存した値＋理由。"""
    p = path or os.path.join(STATE_DIR, "claude.json")
    saved = _read_claude_saved(now, p)
    if live is None or ("error" not in saved and saved["age_min"] <= LIVE_REUSE_MIN):
        return saved
    try:
        _save_claude(live(), now, p)
        return _read_claude_saved(now, p)
    except Exception as e:
        if "error" in saved:
            return {"error": f"{saved['error']}・直接も読めない（{_short_error(e)}）"}
        saved["live_error"] = _short_error(e)
        return saved


def _read_claude_saved(now, p):
    try:
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
    except FileNotFoundError:
        return {"error": "まだ記録なし"}
    rl = d.get("rate_limits") or {}

    def g(k):
        w = rl.get(k) or {}
        return {"used_percent": w.get("used_percentage", w.get("used_percent")), "resets_at_ts": w.get("resets_at")}

    return {"five_hour": g("five_hour"), "weekly": g("seven_day"),
            "age_min": round((now - d.get("saved_at", now)) / 60)}


# ---- Codex: ~/.codex/sessions の token_count イベント ----
def _find_rl(o):
    if isinstance(o, dict):
        if isinstance(o.get("rate_limits"), dict):
            return o["rate_limits"]
        for v in o.values():
            r = _find_rl(v)
            if r:
                return r
    return None


def _iso_to_dt(s):
    """ISO 8601 を datetime に。3.9/3.10 の fromisoformat が受けない Z・小数秒1〜5桁・7桁以上も読む。"""
    s = s.strip().replace("Z", "+00:00")
    m = re.match(r"^(.*T\d{2}:\d{2}:\d{2})\.(\d+)(.*)$", s)
    if m:
        s = f"{m.group(1)}.{(m.group(2) + '000000')[:6]}{m.group(3)}"
    return datetime.datetime.fromisoformat(s)


def _parse_ts(s):
    try:
        return _iso_to_dt(s).timestamp()
    except Exception:
        return None


def pick_codex(lines_by_file, now):
    """lines_by_file: 新しい順のファイルごとの行リスト。
    枠（primary/secondary）が入った最新イベントと、それより新しい「使用量制限」エラーを返す。
    limit_id が codex 以外（premium 等）や枠が null のイベントは無視する。"""
    best, limit_err = None, None
    for lines, mtime in lines_by_file:
        for line in reversed(lines):
            if limit_err is None and "hit your usage limit" in line:
                m = re.search(r"try again at ([0-9:]+ ?[AP]M)", line)
                try:
                    ts = _parse_ts(json.loads(line).get("timestamp", "")) or mtime
                except Exception:
                    ts = mtime
                limit_err = {"at": ts, "retry": m.group(1) if m else None}
            if best is None and '"rate_limits"' in line:
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                rl = _find_rl(ev)
                if rl and isinstance(rl.get("primary"), dict):
                    best = (rl, _parse_ts(ev.get("timestamp", "")) or mtime)
            if best:
                break
        if best:
            break
    return best, limit_err


CODEX_MAX_FILES = 300
CODEX_MAX_AGE_DAYS = 14


def _codex_files(now):
    """新しい順。Codex Desktop が rate_limits:null のセッションを一度に大量に書くことがあるので、
    本数ではなく 300 本・14 日までさかのぼる。"""
    fs = []
    for f in glob.glob(os.path.expanduser("~/.codex/sessions/**/*.jsonl"), recursive=True):
        try:
            fs.append((os.path.getmtime(f), f))
        except OSError:
            pass
    fs.sort(reverse=True)
    cutoff = now - CODEX_MAX_AGE_DAYS * 86400
    return [f for m, f in fs[:CODEX_MAX_FILES] if m >= cutoff]


def _codex_data(files):
    """枠・制限エラーのどちらの手がかりも無いファイルは行に展開せず飛ばす（遅くしない）。"""
    for f in files:
        try:
            with open(f, encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
            mtime = os.path.getmtime(f)
        except OSError:
            continue
        if "hit your usage limit" not in text and not re.search(r'"rate_limits"\s*:\s*\{', text):
            continue
        yield (text.splitlines(), mtime)


def parse_codex_live(result):
    """account/rateLimits/read の返事 → read_codex と同じ形。"""
    rl = (result.get("rateLimitsByLimitId") or {}).get("codex") or result.get("rateLimits") or {}

    def g(k):
        w = rl.get(k) or {}
        return {"used_percent": w.get("usedPercent"), "resets_at_ts": w.get("resetsAt")}

    out = {"five_hour": g("primary"), "weekly": g("secondary"), "age_min": 0}
    if out["five_hour"]["used_percent"] is None and out["weekly"]["used_percent"] is None:
        raise RuntimeError("返事に枠がない（形が変わった可能性）")
    if rl.get("rateLimitReachedType") or result.get("ordinaryUsageAllowed") is False:
        full = [w for w in (out["five_hour"], out["weekly"]) if (w["used_percent"] or 0) >= 100]
        retry = max((w["resets_at_ts"] or 0 for w in full), default=0)
        out["limited"] = True
        out["limit_error"] = {"at": None, "retry": fmt_reset(retry)}
    return out


def fetch_codex_live():
    """app-server に残量を聞くだけ（会話は作らない・モデルは呼ばない）。"""
    init = {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "ai-usage", "version": "1"}}}
    replies = _json_rpc([_bin("codex"), "app-server"], [
        (init, lambda d: d.get("id") == 1),
        ({"method": "initialized"}, None),
        ({"id": 2, "method": "account/rateLimits/read"}, lambda d: d.get("id") == 2),
    ])
    r = replies[-1]
    if "result" not in r:
        raise RuntimeError(str((r.get("error") or {}).get("message") or "返事が不正")[:80])
    return parse_codex_live(r["result"])


def read_codex(now, files=None, live=None):
    """live（fetch_codex_live）を渡すとまず直接読む。失敗したらセッション記録＋理由。"""
    if live is None:
        return _read_codex_logs(now, files)
    try:
        return live()
    except Exception as e:
        out = _read_codex_logs(now, files)
        if "error" in out:
            return {"error": f"{out['error']}・直接も読めない（{_short_error(e)}）"}
        out["live_error"] = _short_error(e)
        return out


def _read_codex_logs(now, files=None):
    files = files if files is not None else _codex_files(now)
    data = _codex_data(files)
    best, err = pick_codex(data, now)
    out = {}
    if best:
        rl, ts = best

        def g(k):
            w = rl.get(k) or {}
            return {"used_percent": w.get("used_percent"), "resets_at_ts": w.get("resets_at")}

        out = {"five_hour": g("primary"), "weekly": g("secondary"), "age_min": round((now - ts) / 60)}
    if err and (not best or err["at"] > _best_ts(best)):
        out["limit_error"] = err
        out["limited"] = True
        out.setdefault("age_min", round((now - err["at"]) / 60))
    if not out:
        return {"error": "記録なし（Codex の枠情報つきセッションが見つからない）"}
    return out


def _best_ts(best):
    return best[1]


# ---- Cursor: キーチェーンの cursor-agent ログイン → api2.cursor.sh（Connect RPC・Bearer）----
# cookie 方式（cursor.com/api/usage-summary）は、トークンが api_key_token 型になって 401 になるため使わない。
def parse_cursor(d):
    plan = d.get("planUsage") or {}
    end = d.get("billingCycleEnd")
    return {"used_percent": plan.get("totalPercentUsed"),
            "resets_at_ts": int(end) / 1000 if end else None,
            "message": d.get("displayMessage")}


def _cursor_token():
    return subprocess.run(["security", "find-generic-password", "-s", "cursor-access-token", "-a", "cursor-user", "-w"],
                          capture_output=True, text=True, timeout=20).stdout.strip()


def _cursor_token_expiring(tok, now=None, margin_sec=300):
    """JWT の exp が近い（または読めない）なら True。トークン本体は出力しない。"""
    import base64
    try:
        pl = tok.split(".")[1]
        pl += "=" * (-len(pl) % 4)
        exp = json.loads(base64.urlsafe_b64decode(pl)).get("exp")
    except Exception:
        return True
    if not isinstance(exp, (int, float)):
        return True
    return exp - (now if now is not None else time.time()) <= margin_sec


def _cursor_refresh():
    """cursor-agent がキーチェーンの refresh token でアクセストークンを更新する（2026-11 時点で約1時間で失効）。"""
    try:
        subprocess.run([_bin("cursor-agent"), "status"], capture_output=True, text=True, timeout=45)
    except Exception:
        pass


def read_cursor():
    import urllib.error
    import urllib.request
    tok = _cursor_token()
    if not tok:
        raise RuntimeError("キーチェーンに Cursor ログインなし（cursor-agent login が必要）")
    if _cursor_token_expiring(tok):
        _cursor_refresh()
        tok = _cursor_token() or tok

    def call(t):
        req = urllib.request.Request(
            "https://api2.cursor.sh/aiserver.v1.DashboardService/GetCurrentPeriodUsage", data=b"{}", method="POST",
            headers={"Authorization": f"Bearer {t}", "Content-Type": "application/json",
                     "Connect-Protocol-Version": "1"})
        return parse_cursor(json.load(urllib.request.urlopen(req, timeout=10)))

    try:
        return call(tok)
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
        _cursor_refresh()
        tok2 = _cursor_token()
        if not tok2 or tok2 == tok:
            raise RuntimeError("Cursor のログインが切れた（cursor-agent login で再ログイン）")
        return call(tok2)


# Chrome 取得（scripts/jarvis_cursor_usage_fetch.py・週1の土曜と、直接読めない時）が残す％。ログイン切れの時の控え
CURSOR_WEB_STATE = os.path.expanduser(
    os.environ.get("JARVIS_CURSOR_USAGE_STATE") or "~/git-repos/.jarvis_state/cursor_usage_watch.json")
CURSOR_WEB_SCRIPT = os.path.expanduser("~/git-repos/scripts/jarvis_cursor_usage_fetch.py")
CURSOR_WEB_PYTHON = os.path.expanduser("~/selenium_env/venv/bin/python")
CURSOR_WEB_REUSE_MIN = 60  # 控えがこれより新しければ、Chrome を開かない
CURSOR_WEB_RETRY_MIN = 30
CURSOR_WEB_TIMEOUT_SEC = 100
CURSOR_WEB_LOGIN_HINT = f"直し方: {CURSOR_WEB_PYTHON} {CURSOR_WEB_SCRIPT} --login".replace(os.path.expanduser("~"), "~")


def read_cursor_monthly(now, live=None, path=None, web=None):
    """live（既定 read_cursor）で直接読む。失敗したら Chrome 取得の値＋測った時刻＋理由（claude・codex と同じ形）。
    控えが CURSOR_WEB_REUSE_MIN より古い（または無い）時は、web（Chrome 取得）で控えを取り直してから読む。
    path を渡した時は、web も渡さない限り取り直さない。"""
    if web is None and path is None:
        web = refresh_cursor_web
    try:
        return {"monthly": (live or read_cursor)(), "age_min": 0}
    except Exception as e:
        why = _short_error(e)
        saved = _read_cursor_web(now, path or CURSOR_WEB_STATE)
        if web and (saved is None or saved["age_min"] > CURSOR_WEB_REUSE_MIN):
            try:
                web()
            except Exception as we:
                why += f"／Chrome 取得も失敗: {_short_error(we)}"
            # 取り直した時刻は now より後になるので、いまの時刻で読む
            saved = _read_cursor_web(max(now, time.time()), path or CURSOR_WEB_STATE) or saved
        if saved is None:
            raise RuntimeError(why) from e
        saved["live_error"] = why
        return saved


def refresh_cursor_web(script=None, python=None, state_dir=None, timeout=CURSOR_WEB_TIMEOUT_SEC):
    """ログイン済みの専用 Chrome（画面なし・約5秒）で控えを取り直す。秘密は受け取らない。
    同時に1つだけ動かし、失敗した後は CURSOR_WEB_RETRY_MIN 分やり直さない。"""
    script, python = script or CURSOR_WEB_SCRIPT, python or CURSOR_WEB_PYTHON
    for f in (script, python):
        if not os.path.exists(f):
            raise RuntimeError(f"{os.path.basename(f)} が無い")
    d = state_dir or STATE_DIR
    os.makedirs(d, exist_ok=True)
    failed = os.path.join(d, "cursor_web_failed")
    with open(os.path.join(d, "cursor_web.lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("ほかの処理が取得中") from None
        if os.path.exists(failed) and time.time() - os.path.getmtime(failed) < CURSOR_WEB_RETRY_MIN * 60:
            raise RuntimeError(f"直前に失敗したので{CURSOR_WEB_RETRY_MIN}分は待つ。{CURSOR_WEB_LOGIN_HINT}")
        # Chrome も同じグループに入れ、時間切れの時に残さない
        p = subprocess.Popen([python, script], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             start_new_session=True)
        try:
            text, _ = p.communicate(timeout=timeout)
            ok = json.loads(text)["status"]["summary"] == 200
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            p.wait()
            ok = False
        except (ValueError, KeyError, TypeError):
            ok = False
        if not ok:
            with open(failed, "w"):
                pass
            raise RuntimeError(CURSOR_WEB_LOGIN_HINT)
        if os.path.exists(failed):
            os.remove(failed)


def _read_cursor_web(now, path):
    """同じ請求月の中で測った値だけ返す。無い・読めない・月が替わった後は None。"""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        pct = float(d["total_pct_used"])
        seen = datetime.datetime.strptime(d["auto_fetched_at"], "%Y-%m-%dT%H:%M:%S%z").timestamp()
        end = datetime.date.fromisoformat(d["billing_cycle_end"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    jst = datetime.timezone(datetime.timedelta(hours=9))
    if seen > now or datetime.datetime.fromtimestamp(now, jst).date() >= end:
        return None
    # 控えの回復は日付だけで時刻が無い。推測の時刻を入れず None にする（履歴の枠の名前にも使わせない）
    return {"monthly": {"used_percent": pct, "resets_at_ts": None, "message": None},
            "age_min": round((now - seen) / 60)}


# ---- Antigravity: `agy -p /usage --output-format json` ----
def read_antigravity():
    env = dict(os.environ, AGY_CLI_DISABLE_AUTO_UPDATE="true")
    r = subprocess.run([os.path.expanduser("~/.local/bin/agy"), "-p", "/usage", "--output-format", "json",
                        "--print-timeout", "20s"], capture_output=True, text=True, timeout=40, env=env)
    d = None
    for line in (r.stdout or "").splitlines() or [r.stdout]:
        line = line.strip()
        if line.startswith("{"):
            try:
                d = json.loads(line)
                break
            except Exception:
                pass
    if d is None:
        try:
            d = json.loads(r.stdout)
        except Exception:
            pass
    if not d or d.get("status") != "SUCCESS" or (d.get("command") or {}).get("name") != "usage":
        msg = (d or {}).get("error") or (r.stderr or r.stdout or "").strip()[:120] or f"rc={r.returncode}"
        raise RuntimeError(msg)
    groups = []
    for g in d["command"]["data"].get("groups", []):
        for b in g.get("buckets", []):
            if b.get("disabled"):
                continue
            rf, rt = b.get("remaining_fraction"), b.get("reset_time")
            ts = _iso_to_dt(rt).timestamp() if rt else None
            groups.append({"group": g.get("name"), "window": b.get("window"),
                           "used_percent": None if rf is None else round((1 - float(rf)) * 100, 1),
                           "resets_at_ts": ts})
    return {"buckets": groups, "age_min": 0}


def render(out, now):
    lines = []
    for name, v in out.items():
        if "error" in v:
            lines.append(f"{name:7} 読めない（{v['error']}）")
        elif "buckets" in v:
            wn = {"weekly": "週枠", "five_hour": "5時間枠", "session": "5時間枠"}
            short = {"Gemini Models": "Gemini", "Claude and GPT models": "Claude/GPT"}
            parts = [window_text(f"{short.get(b['group'], b['group'])} {wn.get(b['window'], b['window'])}", b, now, 0)
                     for b in v["buckets"]]
            lines.append(f"{'antigr':7} " + (" / ".join(parts) if parts else "枠情報なし"))
        elif "monthly" in v:
            m = v["monthly"]
            lines.append(line_text(name, [("月枠", m)], now, v.get("age_min", 0), v.get("live_error")))
        elif v.get("limited") and "five_hour" not in v:
            lines.append(f"{name:7} 制限中（エラー記録・回復目安 {v['limit_error'].get('retry') or '不明'}）"
                         f" ※{fmt_age(v.get('age_min'))}の記録")
        else:
            line = line_text(name, [("5時間枠", v["five_hour"]), ("週枠", v["weekly"])], now, v.get("age_min"),
                             v.get("live_error"))
            if v.get("limited"):
                line += f" ／ 使用量制限エラーを記録（回復目安 {v['limit_error'].get('retry') or '不明'}）"
            lines.append(line)
    return "\n".join(lines)


def main(argv):
    now = time.time()
    out = {}
    out["claude"] = _safe(lambda: read_claude(now, live=fetch_claude_live))
    out["codex"] = _safe(lambda: read_codex(now, live=fetch_codex_live))
    out["cursor"] = _safe(lambda: read_cursor_monthly(now))
    out["antigravity"] = _safe(read_antigravity)
    if "--json" in argv:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(render(out, now))


def _safe(fn):
    try:
        return fn()
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"[:200]}


if __name__ == "__main__":
    main(sys.argv[1:])
