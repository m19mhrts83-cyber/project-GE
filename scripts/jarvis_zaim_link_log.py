#!/usr/bin/env python3
"""Zaim 連携: ボットの行動の記録（アイテム825・アイテム822 の段1・工程 Z07）。

口座ごとの行動（更新を押した・確認コードを入れた・再接続した・同意を更新した）を、1行ずつ
`.jarvis_state/zaim_link_actions.jsonl` に足す。KPI（jarvis_zaim_link_kpi.py）が「何をして成功か」
「人の手なしで回った割合」を数える時の材料になる。

  from jarvis_zaim_link_log import record, account_key
  record(account_key("口座の名前", cfg), "update_press", "stale", "updated", run_id=run_id)

残すのは 6 項目だけ: at・key・action・trigger・result・run_id。**値は入れない**:
  - key は監視の名簿の id、名簿に無い口座は 'x_' ＋ 名前の短いハッシュ（名前そのものは入れない）
  - action / trigger / result は決まった短い語（英小文字・数字・_）だけ。外れた語は 'other' にして捨てる
  - 金額・番号・コード・通知の本文・送り主は、引数にあっても書かない（欄が無い）
書けなくても本線は止めない（record は例外を出さず True/False を返す）。
読む側（load）は壊れた行を飛ばし、ファイルが読めない時は None（「記録なし」と「読めない」を分ける）。

置き場: <state>/zaim_link_actions.jsonl（JARVIS_ZAIM_LINK_LOG に別の道を指定できる。テスト用）。
.jarvis_state は非公開・gitignore。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
ENV_PATH = "JARVIS_ZAIM_LINK_LOG"

# 行動の種類。update_press=連携データの更新を押した／question_code=追加の質問に確認コードを入れた／
# relogin=再接続（jarvis_zaim_reconnect）／consent_renew=同意の更新（段6・jarvis_zaim_consent_renew。
#   結果は renewed＝同意を押して戻った／observed＝見るだけ／止まった理由の語。銀行ごとに有効にするまで記録は出ない）
ACTIONS = ("update_press", "question_code", "relogin", "consent_renew")
# 何が起こしたか。keepalive=先回り（段2）／stale=止まった口座の更新／manual_only=自動取得非対応の口座／
# question=確認コードの許可リストの口座／request=人の依頼／expiry=期限（段3）
TRIGGERS = ("keepalive", "stale", "manual_only", "question", "request", "expiry")
# 結果の語（自由な文は受けない）。成功と数える物は SUCCESS_RESULTS
RESULT_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
SUCCESS_RESULTS = frozenset({"updated", "pressed", "submitted", "sent", "passed", "renewed"})
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_~-]{0,59}$")


def log_path() -> Path:
    raw = (os.environ.get(ENV_PATH) or "").strip()
    if raw:
        return Path(raw).expanduser()
    state = (os.environ.get("JARVIS_ZAIM_STATE_DIR") or "").strip()
    return (Path(state).expanduser() if state else REPO / ".jarvis_state") / "zaim_link_actions.jsonl"


def name_hash(name: str) -> str:
    """名前の短いハッシュ（名前そのものは残さない）。空白と★を除いて揃える。"""
    norm = re.sub(r"[\s★☆　]+", "", str(name or ""))
    return "x_" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:10]


def _needles(acc: dict[str, Any]) -> list[str]:
    n = acc.get("online_match") or acc.get("match") or []
    return [n] if isinstance(n, str) else [x for x in n if x]


def account_key(who: str | dict[str, Any], cfg: dict[str, Any] | None = None) -> str:
    """口座の key。名簿（cfg の accounts）に合えばその id、合わなければ 'x_' ＋ 名前のハッシュ。

    who は画面の行（website / account を持つ dict）か、口座名の文字列（部分一致）。
    KPI 側（jarvis_zaim_link_kpi）と同じ決め方にしてあるので、同じ口座なら同じ key になる。
    """
    accounts = [a for a in ((cfg or {}).get("accounts") or []) if isinstance(a, dict)]
    if isinstance(who, dict):
        import jarvis_zaim_online_accounts as zonline  # 遅延（画面なしの道具から先に呼べるように）

        for acc in accounts:
            if acc.get("unlinkable"):
                continue
            if zonline.match_online_account(_needles(acc), [who]) is not None:
                aid = str(acc.get("id") or "").strip()
                if aid and _KEY_RE.match(aid):
                    return aid
        acc_name = str(who.get("account") or "").strip()
        site = str(who.get("website") or "").strip()
        name = f"{acc_name}（{site}）" if acc_name and site and site not in acc_name else (acc_name or site)
        return name_hash(name)
    name = str(who or "")
    for acc in accounts:
        if acc.get("unlinkable"):
            continue
        needles = [str(acc.get("match") or ""), *_needles(acc)]
        if name and any(m and (m in name or name in m) for m in needles):
            aid = str(acc.get("id") or "").strip()
            if aid and _KEY_RE.match(aid):
                return aid
    return name_hash(name)


def _clean(token: Any, allowed: Iterable[str] | None = None) -> str:
    t = str(token or "").strip().lower()
    if allowed is not None:
        return t if t in allowed else "other"
    return t if RESULT_RE.match(t) else "other"


def record(
    key: str,
    action: str,
    trigger: str,
    result: str,
    *,
    run_id: str = "",
    at: datetime | None = None,
    path: Path | None = None,
) -> bool:
    """行動を1行足す。書けなくても例外は出さない（本線を止めない）。"""
    try:
        k = str(key or "").strip()
        if not _KEY_RE.match(k):
            k = name_hash(k)  # 名前が紛れ込んでも、そのままは残さない
        rid = str(run_id or "")
        entry = {
            "at": (at or datetime.now(JST)).strftime("%Y-%m-%dT%H:%M:%S%z"),
            "key": k,
            "action": _clean(action, ACTIONS),
            "trigger": _clean(trigger, TRIGGERS),
            "result": _clean(result),
            "run_id": rid if re.match(r"^[A-Za-z0-9_.:-]{0,80}$", rid) else "",
        }
        p = path or log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except Exception as e:  # noqa: BLE001 — 記録の失敗で本線を止めない
        print(f"# zaim_link_log skip: {type(e).__name__}", file=sys.stderr)
        return False


def result_word(r: dict[str, Any]) -> str:
    """bank_sync_manual の結果の dict → 記録の結果の語。

    run_manual_only: result が updated / pending / needs_human。
    update_one: ok と reason（captcha / otp_required / not found など）。ok は「押せた」だけで、更新の確認はまだ。
    """
    res = r.get("result")
    if res:
        return _clean(res)
    if r.get("ok"):
        return "submitted" if r.get("otp") == "submitted" or r.get("captcha") == "passed" else "pressed"
    return _clean(str(r.get("reason") or "failed").replace(" ", "_"))


def record_results(
    results: Iterable[dict[str, Any]],
    cfg: dict[str, Any] | None,
    *,
    trigger: str,
    run_id: str = "",
    action: str = "update_press",
    triggers: dict[str, str] | None = None,
) -> int:
    """結果の一覧を1行ずつ記録する。書けた件数を返す。triggers は口座名 → 個別の trigger（任意）。"""
    n = 0
    for r in results or []:
        name = str(r.get("name") or "")
        if not name:
            continue
        key = account_key(name, cfg)
        trig = (triggers or {}).get(name, trigger)
        if record(key, action, trig, result_word(r), run_id=run_id):
            n += 1
        if r.get("question"):  # 追加の質問に確認コードを入れた（結果は sent / no_code など）
            if record(key, "question_code", trig, str(r.get("question")), run_id=run_id):
                n += 1
    return n


def load(*, days: int | None = 30, now: datetime | None = None, path: Path | None = None) -> list[dict[str, Any]] | None:
    """記録を読む。ファイルが無ければ []（まだ何も記録していない）。読めない時は None。壊れた行は飛ばす。"""
    p = path or log_path()
    if not p.exists():
        return []
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    since = None
    if days is not None:
        since = ((now or datetime.now(JST)) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S%z")
    out: list[dict[str, Any]] = []
    for line in text.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict) or not e.get("key") or not e.get("at"):
            continue
        if since and str(e["at"]) < since:
            continue
        out.append(e)
    return out


def is_success(entry: dict[str, Any]) -> bool:
    return str(entry.get("result") or "") in SUCCESS_RESULTS


def main(argv: list[str] | None = None) -> int:
    """件数だけ出す（口座の key も出さない）。 python3 scripts/jarvis_zaim_link_log.py --status"""
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--status", action="store_true", help="直近30日の件数を出す")
    ap.parse_args(argv)
    rows = load(days=30)
    if rows is None:
        print("zaim_link_actions: 読めない")
        return 1
    ok = sum(1 for r in rows if is_success(r))
    print(f"zaim_link_actions: 直近30日 {len(rows)}件（成功 {ok}・口座 {len({r['key'] for r in rows})}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
