"""618: 同じ週の中で、どの取得元を自動で取り直すか（純粋関数だけ）。

- 取り直すのは、今週の回で失敗した物だけ。成功した物・手入力・対象外は触らない。
- 失敗（error）は次の日以降の回で取り直す。時間外・メンテナンスの skipped は同じ日の後の回でもよい。
- 認証の失敗は、ロックを避けるため自動では取り直さない（人が直してから --only … で取り直す）。
- ID・パスワードで金融サイトへ直接入る取得元は、通信・表示待ちなど「認証と無関係」と分かる失敗だけを、週1回まで。
- Zaim へ書く処理の失敗は、二重登録を避けるため自動では繰り返さない。元の残高を取り直した時に、まだ一度も
  書いていない物だけ続けて動かす。
"""
from __future__ import annotations

import re
from typing import Any, Mapping

AUTH_RE = re.compile(
    r"ログイン|認証|パスワード|資格情報|確認番号|確認コード|ワンタイム|ロック|OTP|MFA|LG-0\d\d|WPIE"
    r"|log[ -]?in|sign[ _-]?in|password|credential|unauthorized|forbidden|captcha|\b40[13]\b",
    re.I,
)
# ログイン操作より手前、または通信そのものの失敗
TRANSIENT_RE = re.compile(
    r"タイムアウト|timed? ?out|timeout|net::ERR|ECONN|connection|接続|名前解決|vault_read_failed|save_failed|#branchNo",
    re.I,
)
HOURS_WORDS = ("時間外", "メンテナンス", "9:00", "5:00–8:00")
DEPENDENT = {"akatsuki_bond": "akatsuki_zaim", "bloomo": "bloomo_zaim"}
WRITERS = frozenset(DEPENDENT.values())
MAX_RETRIES = 2
MAX_RETRIES_DIRECT = 1


URL_RE = re.compile(r"https?://\S+")


def _reason(rec: Mapping[str, Any]) -> str:
    # URL の中の "login" を認証の失敗と取り違えない
    return URL_RE.sub(" ", str(rec.get("reason") or ""))


def is_direct_login(target: str) -> bool:
    return target in ("axa_life", "akatsuki_bond") or target.startswith(("sony_", "prudential_"))


def is_hours_skip(rec: Mapping[str, Any]) -> bool:
    return rec.get("status") == "skipped" and any(w in str(rec.get("reason") or "") for w in HOURS_WORDS)


def is_auth_failure(rec: Mapping[str, Any]) -> bool:
    return rec.get("status") == "error" and bool(AUTH_RE.search(_reason(rec)))


def retryable(target: str, rec: Mapping[str, Any], today: str, *, fallback_day: str = "") -> bool:
    if target in WRITERS:
        return False
    if is_hours_skip(rec):
        return True
    if rec.get("status") != "error" or is_auth_failure(rec):
        return False
    attempted = str(rec.get("attempted_on") or fallback_day)
    if not attempted or attempted >= today:
        return False
    done = int(rec.get("auto_retries") or 0)
    if is_direct_login(target):
        return done < MAX_RETRIES_DIRECT and bool(TRANSIENT_RE.search(_reason(rec)))
    return done < MAX_RETRIES


def weekly_retry_targets(state: Mapping[str, Any], known: tuple[str, ...], today: str) -> list[str]:
    """今週の状態から、次に取り直す取得元を返す（無ければ空）。"""
    sources = state.get("sources")
    if not isinstance(sources, dict):
        return []
    fallback = str(state.get("finished_at") or "")[:10]
    holdings = state.get("holdings_failed") or []
    picked = []
    for target in known:
        rec = sources.get(target)
        if not isinstance(rec, dict):
            continue
        # 合計は取れたが内訳だけ落ちた口座は、合計と内訳の日をそろえるため両方取り直す
        if target in holdings and rec.get("status") == "ok":
            rec = {**rec, "status": "error", "reason": "holdings_failed"}
        if retryable(target, rec, today, fallback_day=fallback):
            picked.append(target)
    for origin, writer in DEPENDENT.items():
        rec = sources.get(writer)
        if origin in picked and writer in known and (not isinstance(rec, dict) or rec.get("status") == "skipped"):
            picked.append(writer)
    return picked
