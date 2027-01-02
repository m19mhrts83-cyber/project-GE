#!/usr/bin/env python3
"""Post a simple message to Slack Incoming Webhook (AIエージェントチーム).

Secrets (`.env.jarvis_private`):
  SLACK_WEBHOOK_AI_TEAM_REPORT / CONSULT / OPS / HUB（#ai-hub）
  / DEAL_ACTIVE（#deal-active）
未設定チャンネルは REPORT にフォールバック（本文先頭に 【#consult】等を付ける）。

状態の色（2026-11-10 松野さん・共通ルール18）: 本文に「判定:」行が無ければ、2行目に
「判定: 🟢／🟡／🔴 …」を自動で入れる（jarvis_slack_signal.py）。--signal で明示、
JARVIS_SLACK_SIGNAL_DISABLE=1 で付けない。推定: 本文の🔴🟡🟢行の一番悪い色 →
【相談】【ops】【要手当て】などの札や #consult は🔴 → #ops は失敗の語があれば🔴 → それ以外🟢。
運用系は --quiet-green-after <立ち上げ・変更日> を付けると、7日を過ぎた🟢は投稿しない。

名前とアイコン（2026-11-30 松野さん・案C）: --agent に社員番号（または室 100／300…・hawk）を
渡すと、その室の隊長の名前とアイコンで出す（無ければ --username の番号、それも無ければ 000 シャア大佐）。
表は apps/jarvis-dashboard/data/slackCaptainFaces.json。SLACK_BOT_TOKEN に chat:write.customize が
ある時だけ chat.postMessage で同じチャンネルへ出し、権限が無い・失敗した時は今の Webhook で出す
（jarvis_slack_captain.py）。--dry-run は出し方だけ表示して投稿しない。

FB スレ案内フッタは既定オフ（2026-10-25）。付けるなら JARVIS_SLACK_FB_FOOTER_ENABLE=1。
--no-fb-footer / JARVIS_SLACK_FB_FOOTER_DISABLE=1 は常にオフ。
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import socket
import http.client
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_slack_report_fb_lib import append_fb_footer  # noqa: E402
import jarvis_slack_captain as captain  # noqa: E402
import jarvis_slack_signal as sig  # noqa: E402

# 論理名 → 正規キー
_CHANNEL_ALIASES = {
    "ai-hub": "hub",
    "ai_hub": "hub",
    "deal-active": "deal",
    "deal_active": "deal",
}

_DISPLAY = {
    "hub": "ai-hub",
    "deal": "deal-active",
}


def _normalize_channel(channel: str) -> str:
    ch = (channel or "report").strip().lstrip("#").lower()
    ch = _CHANNEL_ALIASES.get(ch, ch)
    if ch not in ("report", "consult", "ops", "hub", "deal"):
        ch = "report"
    return ch


def _display_name(ch: str) -> str:
    return _DISPLAY.get(ch, ch)


# 同一本文の連投防止（317／116／メール要対応などの二重投稿対策）
DEDUPE_TTL_DEFAULT = 1800
DEDUPE_PATH = (
    Path(__file__).resolve().parents[1] / ".jarvis_state" / "slack_webhook_dedupe.json"
)


# 先頭行の札 → 色。札が無ければ本文の印やチャンネルで決める
_RED_TAGS = ("【相談】", "【要手当て】", "【ops】", "【要判断】", "【失敗】")
_FAIL_WORDS = ("失敗", "❌", "エラー")
_ITEM_ICONS = {"🔴": "red", "🟡": "yellow", "🟢": "green"}
QUIET_GREEN_DAYS = 7


def existing_signal(text: str) -> str | None:
    """本文に「判定:」行があればその色。無ければ None。"""
    for ln in (text or "").splitlines()[:6]:
        ln = ln.strip()
        if ln.startswith("判定:"):
            for ic, lv in _ITEM_ICONS.items():
                if ic in ln:
                    return lv
            return "none"
    return None


_LEAD_ICONS = {
    "🔴": "red", ":red_circle:": "red",
    "🟡": "yellow", ":large_yellow_circle:": "yellow",
    "🟢": "green", ":large_green_circle:": "green",
}


def lead_color(line: str) -> str | None:
    """行の先頭の色の印（🟢／🟡／🔴、Slack の :large_green_circle: 形も）。無ければ None。"""
    ln = (line or "").lstrip()
    for ic, lv in _LEAD_ICONS.items():
        if ln.startswith(ic):
            return lv
    return None


def guess_signal(text: str, channel: str) -> str | None:
    """色を推定する。hub／deal（AI間・案件板）は付けない（None）。"""
    if channel not in ("report", "consult", "ops"):
        return None
    lines = (text or "").strip().splitlines()
    first = lines[0] if lines else ""
    marks = [lv for ln in lines[1:] for ic, lv in _ITEM_ICONS.items() if ln.lstrip().startswith(ic)]
    if marks:
        return sig.worst(marks)
    # 見出しの先頭に色の印があれば、書いた側の色に従う。#consult の既定（🔴）で上書きしない
    # （313「🟢 Todoist の片付けを反映しました」が「判定: 🔴 要対応」になり /kpi/red の赤に見えていた・2026-12-24 アイテム589）
    lead = lead_color(first)
    if lead:
        return lead
    if any(t in first for t in _RED_TAGS) or "失敗" in first:
        return "red"
    if channel == "consult":
        return "red"
    if channel == "ops" and any(w in (text or "") for w in _FAIL_WORDS):
        return "red"
    return "green"


def ensure_signal(text: str, channel: str, level: str | None = None) -> str:
    """「判定:」行が無ければ2行目に入れる。既にあれば触らない。"""
    if os.environ.get("JARVIS_SLACK_SIGNAL_DISABLE") == "1" or not text:
        return text
    if existing_signal(text) is not None:
        return text
    lv = level or guess_signal(text, channel)
    if not lv:
        return text
    head, sep, rest = text.partition("\n")
    return f"{head}\n{sig.head_line(lv)}" + (f"\n{rest}" if sep else "")


def quiet_green(text: str, since: str | None, today: str | None = None) -> bool:
    """便りがないのが良い便り（2026-11-10 松野さん）。
    立ち上げ・変更日 since から 7 日を過ぎた 🟢 は投稿しない。"""
    if not since or existing_signal(text) != "green":
        return False
    from datetime import date, timedelta
    try:
        start = date.fromisoformat(since)
    except ValueError:
        return False
    now = date.fromisoformat(today) if today else date.today()
    return now >= start + timedelta(days=QUIET_GREEN_DAYS)


def _dedupe_ttl() -> int:
    raw = (os.environ.get("JARVIS_SLACK_DEDUPE_TTL_SEC") or "").strip()
    if raw.isdigit():
        return int(raw)
    return DEDUPE_TTL_DEFAULT


def _dedupe_disabled() -> bool:
    return (os.environ.get("JARVIS_SLACK_DEDUPE_DISABLE") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _dedupe_key(channel: str, text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]
    return f"{channel}|{digest}"


def _load_dedupe() -> dict[str, float]:
    try:
        raw = json.loads(DEDUPE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {str(k): float(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def _save_dedupe(state: dict[str, float], *, ttl: int) -> None:
    cutoff = time.time() - max(ttl, 60) * 4
    pruned = {k: v for k, v in state.items() if v >= cutoff}
    DEDUPE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = DEDUPE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(pruned, ensure_ascii=False), encoding="utf-8")
    tmp.replace(DEDUPE_PATH)


def recent_duplicate_age(key: str, *, ttl: int) -> float | None:
    """同じ本文を ttl 秒以内に投稿していれば経過秒を返す。"""
    if _dedupe_disabled():
        return None
    lock = DEDUPE_PATH.with_suffix(".lock")
    DEDUPE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            state = _load_dedupe()
            ts = state.get(key)
            if ts is None:
                return None
            age = time.time() - ts
            return age if age < ttl else None
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def remember_post(key: str, *, ttl: int) -> None:
    lock = DEDUPE_PATH.with_suffix(".lock")
    DEDUPE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            state = _load_dedupe()
            state[key] = time.time()
            _save_dedupe(state, ttl=ttl)
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _webhook_for(channel: str) -> tuple[str, str, bool]:
    """Return (url, resolved_channel, used_fallback)."""
    ch = _normalize_channel(channel)
    env_map = {
        "report": "SLACK_WEBHOOK_AI_TEAM_REPORT",
        "consult": "SLACK_WEBHOOK_AI_TEAM_CONSULT",
        "ops": "SLACK_WEBHOOK_AI_TEAM_OPS",
        "hub": "SLACK_WEBHOOK_AI_TEAM_HUB",
        "deal": "SLACK_WEBHOOK_AI_TEAM_DEAL_ACTIVE",
    }
    url = (os.environ.get(env_map[ch]) or "").strip()
    if url:
        return url, ch, False
    # hub（#ai-hub）は #report に落とさない（2026-12-18 松野さん・アイテム410:
    # 「【#ai-hub】」付きで #report に届いていた）。宛先が無ければ main が投稿せず控えだけ残す。
    if ch == "hub":
        return "", ch, False
    # fallback: REPORT（専用 Webhook が無いとき）
    report = (os.environ.get("SLACK_WEBHOOK_AI_TEAM_REPORT") or "").strip()
    if report and ch != "report":
        return report, "report", True
    if report:
        return report, "report", False
    return "", ch, False


# 終了コード: 0=送信成功 / 1=送信失敗（届いていないと確定できる＝HTTP エラー・接続できず）
#             / 2=Webhook 未設定（未送信）/ 4=結果不明（送った後に応答待ちで切れた等。届いた可能性がある）
EXIT_UNKNOWN = 4


def classify_exception(e: BaseException) -> int:
    """送信中の例外が『届いていないと確定』か『結果不明』か。不明なものは再投稿してはいけない（614 P1）。"""
    if isinstance(e, urllib.error.URLError):
        return 1  # urlopen は接続段階の失敗（名前解決・接続拒否・接続タイムアウト）を URLError で包む＝届いていない
    if isinstance(e, ValueError):
        return 1  # URL の形式不正など、送る前に失敗
    if isinstance(e, (socket.timeout, TimeoutError, ConnectionResetError, http.client.HTTPException)):
        return EXIT_UNKNOWN  # 送ったあと応答待ちで切れた＝届いた可能性
    return EXIT_UNKNOWN  # 分からないものは不明側（再投稿しない）


_CONSULT_OP_ENV = Path(__file__).resolve().parent.parent / "config" / "op" / "slack_consult.env"
_OP_AGENT_RUN = Path(__file__).resolve().parent / "jarvis_op_agent_run.sh"


def _reexec_under_op_for_consult() -> None:
    """#consult の通知先は 1Password（エージェント保管庫）に置く（2027-01-03 アイテム622）。

    環境に SLACK_WEBHOOK_AI_TEAM_CONSULT が無い Mac では、jarvis_op_agent_run.sh（op run）の下で
    自分を起動し直して、実行中だけ環境変数で受け取る。値は起動引数に載らない。
    GHA など環境に既にある時・op が無い時・直接の起動でない時（テスト等）・JARVIS_SLACK_CONSULT_OP_DISABLE=1 の時は何もしない
    （その時は従来どおり REPORT へ【#consult】付きで落ちる）。
    """
    if (os.environ.get("SLACK_WEBHOOK_AI_TEAM_CONSULT") or "").strip():
        return
    if os.environ.get("JARVIS_OP_AGENT_RUN") or os.environ.get("JARVIS_SLACK_CONSULT_OP_DISABLE") == "1":
        return
    # このスクリプトを直接起動した時だけ（テストや他から main() を呼んだ時はプロセスを置き換えない）
    if not sys.argv or Path(sys.argv[0]).resolve() != Path(__file__).resolve():
        return
    op_bin = os.environ.get("OP_BIN") or "/usr/local/bin/op"
    if sys.platform != "darwin" or not _OP_AGENT_RUN.is_file() or not _CONSULT_OP_ENV.is_file():
        return
    if not os.access(op_bin, os.X_OK):
        return
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(
        str(_OP_AGENT_RUN),
        [str(_OP_AGENT_RUN), str(_CONSULT_OP_ENV), sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]],
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--channel",
        default="report",
        help=(
            "論理名: report | consult | ops | hub | deal "
            "（別名: ai-hub / deal-active）"
        ),
    )
    ap.add_argument("--text", required=True, help="投稿本文")
    ap.add_argument(
        "--username",
        default="Jarvis AI Team",
        help="表示名（Webhook では Slack が無視する。--agent が無い時は中の社員番号で隊長を選ぶ）",
    )
    ap.add_argument(
        "--agent",
        "--room",
        dest="agent",
        default=None,
        help="社員番号（114・S9）か室（100／300／500／600／000）か hawk。その室の隊長の名前とアイコンで出す",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="投稿せず、送り先・名前・出し方と本文を表示する",
    )
    ap.add_argument(
        "--no-fb-footer",
        action="store_true",
        help="report/consult 末尾の FB スレ案内を付けない",
    )
    ap.add_argument(
        "--signal",
        choices=["green", "yellow", "red", "none", "off"],
        default=None,
        help="状態の色を明示（既定は札とチャンネルから推定。off で付けない）",
    )
    ap.add_argument(
        "--quiet-green-after",
        metavar="YYYY-MM-DD",
        default=None,
        help="運用系の立ち上げ・変更日。そこから7日を過ぎた 🟢 は投稿しない（便りがないのが良い便り）",
    )
    ap.add_argument(
        "--no-unfurl",
        action="store_true",
        help="リンク展開を止める（unfurl_links / unfurl_media を false）。承認リンク入りの投稿で使う（アイテム391）",
    )
    ap.add_argument(
        "--allow-duplicate",
        action="store_true",
        help="同一本文でも直近投稿を無視して再投稿する（既定は TTL 内スキップ）",
    )
    ap.add_argument("--thread-ts", default="", help="既存投稿のスレッドへ返信する")
    ap.add_argument("--receipt-file", type=Path, help="送信結果と投稿 ts をローカルJSONに残す（本文・秘密は含まない）")
    args = ap.parse_args()

    def receipt(status: str, *, ts: str = "", channel: str = "") -> None:
        if args.receipt_file:
            args.receipt_file.write_text(json.dumps({"status": status, "ts": ts, "channel": channel}), encoding="utf-8")

    requested = _normalize_channel(args.channel)
    display = _display_name(requested)
    if requested == "consult" and not args.dry_run:
        _reexec_under_op_for_consult()
    url, resolved, fallback = _webhook_for(args.channel)
    if not url and requested == "hub":
        try:
            import jarvis_quiet_report as quiet_report  # noqa: WPS433

            quiet_report.record("slack_hub_no_webhook", args.text)
        except Exception as e:  # noqa: BLE001
            print(f"# 控え保存 skip: {type(e).__name__}", file=sys.stderr)
        print("⏭ #ai-hub の Webhook 未設定のため投稿しない（#report には落とさない）")
        return 0
    if not url:
        print(
            "❌ Webhook URL がありません。"
            " .env.jarvis_private に SLACK_WEBHOOK_AI_TEAM_REPORT"
            "（任意: CONSULT / OPS / HUB / DEAL_ACTIVE）を設定してください。",
            file=sys.stderr,
        )
        return 2

    text = args.text
    if args.signal != "off":
        text = ensure_signal(text, requested, args.signal)
    if quiet_green(text, args.quiet_green_after):
        print(f"⏭ 🟢 安定稼働（{args.quiet_green_after} から7日超）のため投稿しない")
        return 0
    if fallback and requested != resolved:
        text = f"【#{display}】\n{text}"
    # FB 案内は論理チャンネル（requested）基準。fallback で #report に落ちても consult なら付ける
    if not args.no_fb_footer:
        text = append_fb_footer(text, channel=requested)
    resolved_display = _display_name(resolved)

    who = args.agent or args.username
    if args.dry_run:
        _, why = captain.route(url)
        name = captain.face_for(who).get("username") or "（表が読めない）"
        way = f"chat.postMessage（名前「{name}」）" if not why else f"Webhook（隊長の名前にしない理由: {why}／権限が入れば「{name}」）"
        print(f"# dry-run: #{resolved_display} へ {way}\n{text}")
        return 0

    # 同一本文の連投防止（別スクリプト間の二重投稿もここで潰す）
    ttl = _dedupe_ttl()
    dedupe_key = _dedupe_key(resolved + (f"|{args.thread_ts}" if args.thread_ts else ""), text)
    if not args.allow_duplicate:
        age = recent_duplicate_age(dedupe_key, ttl=ttl)
        if age is not None:
            print(
                f"⏭ Slack webhook duplicate skip: #{resolved_display} "
                f"same text {int(age)}s ago (ttl={ttl}s)"
            )
            return 0

    no_unfurl = {"unfurl_links": False, "unfurl_media": False} if args.no_unfurl else {}
    cap = captain.post_as_captain(url, {"text": text, **no_unfurl}, who, thread_ts=args.thread_ts or None)
    if cap.sent:
        receipt("sent", ts=cap.ts, channel=cap.channel)
        remember_post(dedupe_key, ttl=ttl)
        fb = " fallback→#report" if fallback else ""
        print(
            f"✅ Slack webhook OK（隊長名義・chat.postMessage） "
            f"requested=#{display} resolved=#{resolved_display}{fb}"
        )
        return 0
    if cap.unknown:
        receipt("unknown")
        print(f"❌ Slack post failed: {cap.reason}（結果不明: 届いた可能性あり）", file=sys.stderr)
        return EXIT_UNKNOWN
    if cap.reason not in ("disabled", "no_bot_token", "unknown_destination", f"missing_scope:{captain.SCOPE}"):
        print(f"# captain post → Webhook へ戻す: {cap.reason}", file=sys.stderr)

    payload = {"text": text, "username": args.username, **no_unfurl}
    if args.thread_ts:
        payload["thread_ts"] = args.thread_ts
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            receipt("sent")  # Incoming Webhook は ts を返さない。必要なら履歴で親を照合する。
            remember_post(dedupe_key, ttl=ttl)
            fb = " fallback→#report" if fallback else ""
            print(
                f"✅ Slack webhook OK status={resp.status} "
                f"requested=#{display} resolved=#{resolved_display}{fb} body={body!r}"
            )
            return 0
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        print(f"❌ Slack webhook HTTP {e.code}: {err}", file=sys.stderr)
        return 1
    except Exception as e:
        rc = classify_exception(e)
        receipt("unknown" if rc == EXIT_UNKNOWN else "failed")
        print(
            f"❌ Slack webhook failed: {e}"
            + ("（結果不明: 届いた可能性あり）" if rc == EXIT_UNKNOWN else ""),
            file=sys.stderr,
        )
        return rc


if __name__ == "__main__":
    raise SystemExit(main())
