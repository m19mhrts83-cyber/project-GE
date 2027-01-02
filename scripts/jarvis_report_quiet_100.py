#!/usr/bin/env python3
"""100室（111／114／116）の定時の Slack の出し分け — 設定の1か所（2026-12-11 大佐の決定・松野さん了承）。

新ルール:
  - #report に出すのは 🔴止まった・🙏頼む・判断が要る物だけ。1投稿5行まで。
  - 正常（🟢/⚪）・0件・前回と同じ中身は #report に出さない。
  - 連携用の物は #ai-hub のスレッドへ（チャンネル直下に流さない）。

値を変える時は「差し替え」の印の行だけ直す。全部を元に戻す時は
JARVIS_REPORT_QUIET_100=0（env）で、以前の出し方（#report へ毎回）に戻る。

変えない物: 114 Bレーン（#consult の判断カード）・116 の【メール要対応】カード（#consult）・117・Orca の自動化。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from jarvis_personal_config import personal_value

# --- 設定（差し替え） --------------------------------------------------------
REPORT_CHANNEL_ID = personal_value("SLACK_CHANNEL_REPORT")  # 差し替え: #report
AI_HUB_CHANNEL_ID = personal_value("SLACK_CHANNEL_AI_HUB")  # 差し替え: #ai-hub
REPORT_MAX_LINES = 5  # 差し替え: #report／スレッド返信の1投稿の行数の上限

P111_POST_GREEN = False  # 差し替え: True で 111 の正常（🟢）も #report に出す（旧の出し方）
P116_POST_ZERO_LINE = False  # 差し替え: True で 116 の「要対応0件」1行を #report に出す（旧の出し方）
P115_POST_NORMAL = False  # 差し替え: True で 115 の正常（✅済）も #report に出す（旧の出し方）
P114_POST_QUEUED = False  # 差し替え: True で 114 A の「送信キューに積んだ」済み報告も #report に出す（旧の出し方）
P114_C_TO_HUB = True  # 差し替え: False で 114 Cレーンのサマリを #report に戻す（旧の出し方）
P114_C_HUB_THREAD_TS = ""  # 差し替え: 固定スレッドの ts（例 "1797000000.123456"）。空ならその日の親1通を立てて返信
# ---------------------------------------------------------------------------

ROLLBACK_ENV = "JARVIS_REPORT_QUIET_100"


def quiet_on() -> bool:
    """新ルールが効いているか。env JARVIS_REPORT_QUIET_100=0 で全部旧の出し方に戻す。"""
    v = (os.environ.get(ROLLBACK_ENV) or "").strip().lower()
    return v not in ("0", "false", "no", "off")


def should_post_111(*, failed: bool) -> bool:
    """111 昼・夜の #report。失敗（🔴/🟡＝要対応）がある時だけ出す。"""
    if failed:
        return True
    return P111_POST_GREEN or not quiet_on()


def should_post_116_zero() -> bool:
    """116 の「要対応0件」1行。新ルールでは出さない（1件以上は #consult のカードのまま）。"""
    return P116_POST_ZERO_LINE or not quiet_on()


def should_post_115_normal() -> bool:
    """115 の正常（✅済）の #report。出さない（要約は output/ と実行記録に残る）。

    🟡途中・🔴止まった（#ops）・🙏頼む（#consult）はこの関数の対象外で、今までどおり出る。
    """
    return P115_POST_NORMAL or not quiet_on()


def should_post_114_queued() -> bool:
    """114 A の「送信キューに積んだ」済み報告の #report。出さない（結果は 114 の実行ログに残る）。"""
    return P114_POST_QUEUED or not quiet_on()


def c_digest_to_hub() -> bool:
    """114 Cレーンのサマリを #ai-hub のスレッドへ出すか（False なら旧どおり #report）。"""
    return P114_C_TO_HUB and quiet_on()


def clip_lines(text: str, limit: int = REPORT_MAX_LINES) -> str:
    """空行を詰めて limit 行まで。切った時は最後の行を「…ほか N行（ログ参照）」にする。"""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) <= limit:
        return "\n".join(lines)
    keep = lines[: max(1, limit - 1)]
    keep.append(f"…ほか {len(lines) - len(keep)}行（ログ参照）")
    return "\n".join(keep)


def hub_parent_text(agent_label: str, day: str) -> str:
    """その日の親1通（中身は返信に入れる）。"""
    return f"【{agent_label}】{day} の控え（連携用・中身はスレッド）"


def _post(tok: str, body: dict[str, Any]) -> dict[str, Any]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import jarvis_slack_captain as captain  # noqa: E402

    res = captain._post_message(tok, body)  # noqa: SLF001 — 同じリポの送信1回の部品を使う
    return {"ok": res.sent, "ts": res.ts, "error": "" if res.sent else (res.reason or res.status)}


def post_hub_thread(
    text: str,
    *,
    agent: str,
    agent_label: str,
    day: str,
    parent_ts: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """#ai-hub のスレッドに返信する。parent_ts（固定スレッド or その日の親）が無ければ親を1通立てる。

    チャンネル ID の変数が無い・Bot トークンが無い・親が立たない時は出さない（チャンネル直下や #report には落とさない）。
    戻り: {ok, parent_ts, ts, error}
    """
    body_text = clip_lines(text)
    thread = (parent_ts or "").strip()
    if not AI_HUB_CHANNEL_ID:
        print("# #ai-hub に出せません: 変数 SLACK_CHANNEL_AI_HUB が未設定（.env.jarvis_private に設定）", file=sys.stderr)
        return {"ok": False, "error": "no_channel_id:SLACK_CHANNEL_AI_HUB", "parent_ts": thread, "ts": ""}
    if dry_run:
        where = f"thread_ts={thread}" if thread else "親を立てて返信"
        print(f"[dry-run] #ai-hub({AI_HUB_CHANNEL_ID}) {where}:\n{body_text}")
        return {"ok": True, "dry_run": True, "parent_ts": thread or "dry-run-parent", "ts": "dry-run"}

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import jarvis_slack_captain as captain  # noqa: E402

    tok = captain.token()
    if not tok:
        return {"ok": False, "error": "no_bot_token", "parent_ts": thread, "ts": ""}
    face = captain.face_fields(agent, tok)
    if not thread:
        pr = _post(tok, {"channel": AI_HUB_CHANNEL_ID, "text": hub_parent_text(agent_label, day), **face})
        if not pr["ok"]:
            return {"ok": False, "error": f"parent:{pr['error']}", "parent_ts": "", "ts": ""}
        thread = pr["ts"]
    rr = _post(tok, {"channel": AI_HUB_CHANNEL_ID, "text": body_text, "thread_ts": thread, **face})
    return {"ok": rr["ok"], "error": rr["error"], "parent_ts": thread, "ts": rr["ts"]}
