#!/usr/bin/env python3
"""Zaim 連携: 同意の自動更新の枠組み（アイテム822 段6a・工程 Z09／Z10）。

**この段で入るのは枠組みだけ。銀行のページを開く実装（ブラウザを動かす Session）は入っていない。**
CLI にあるのは --dry-run（何も開かない・何も押さない・値を取り出さない）だけで、本番の引数は無い。
銀行ごとの有効化（段6b）は、写しの了承 → 写しの回 → 設定づくり → 見るだけの回 → 権限の文の了承 → 1回だけ本番 → 定時、の順。

  python scripts/jarvis_zaim_consent_renew.py --dry-run               # 同意の設定があるサイト全部
  python scripts/jarvis_zaim_consent_renew.py --dry-run --site <id>   # 1 サイトだけ
  python scripts/jarvis_zaim_consent_renew.py --dry-run --as-mode armed_once   # 台帳がまだ human の時に、その動かし方で設定を確かめる

中身:
  select_targets  Z09: 同意を試してよい条件を全部満たすサイトだけ選ぶ（外れた理由の語つき）
  renew_one       Z10: 手順と止まる条件。Session（画面を動かす側）は引数で受ける。テストは偽の Session だけ
  check_consent_page  同意ページの確かめ: 権限が読み取りの許可リストに全部入っている／禁止の語が無い／規約の文の指紋が同じ
  dry_run         設定・保管庫の欄の有無・コードの届く道・台帳・方針の記録を確かめるだけ

止まる理由（STOP_REASONS）: password_wrong（パスワード違い・打ち直し0回）／locked（ロック）／
scope_not_readonly（権限が照会だけでない）／terms_changed（規約の文が確かめ済みの物と違う）ほか。
止まったら、その銀行の自動を止め（再ログイン台帳 stop ＋ 同意の台帳 renew_mode=stopped）、依頼の行を作る。
同じ回にやり直さない。次に動くのは、人が停止を解いた後。

同意の台帳への記録（jarvis_zaim_consent_ledger）:
  - 押した時: bot_consent_at・run・設定のハッシュ（record_bot_consent）。行動の記録にも consent_renew / renewed
  - 「押した」だけでは同意日を動かさない。注意文が消えて最終更新が進んだのを台帳の --update（Z11）が見た時に granted_by=bot

守り:
  - 値（番号・パスワード・確認コード）は、戻り値・監査・行動の記録・台帳・見るだけの記録・例外のどれにも出さない。
    画面を動かす側の例外文は捨てる。画面の写真は撮らない。DEBUG=pw:* の時は動かない
  - 「連携を解除」「リセット」は押さない。送金・振込の画面には入らない（URL ガードは jarvis_relogin_sites）
  - 方針の記録（zaim_auto_policy.private.json）が読めない時は「了承なし」ではなく「読めない」として動かさない
  - 止めスイッチ: JARVIS_ZAIM_CONSENT_RENEW_DISABLE=1／全体停止 JARVIS_RELOGIN_DISABLE=1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_credential_store as store  # noqa: E402
import jarvis_login_otp as login_otp  # noqa: E402
import jarvis_relogin_audit as audit  # noqa: E402
import jarvis_relogin_ledger as ledger  # noqa: E402
import jarvis_relogin_site_run as site_run  # noqa: E402
import jarvis_relogin_sites as sites_mod  # noqa: E402
import jarvis_zaim_consent_ledger as cl  # noqa: E402
import jarvis_zaim_link_log as linklog  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
ENV_POLICY = "JARVIS_ZAIM_AUTO_POLICY"
ENV_DISABLE = "JARVIS_ZAIM_CONSENT_RENEW_DISABLE"
ENV_OBSERVE = "JARVIS_ZAIM_CONSENT_OBSERVE_LOG"

DAILY_LIMIT = 1                       # 1 つの銀行で 1 日 1 回まで
PRESS_MODES = ("armed_once", "auto")  # 同意を押す動かし方。observe は押さない
BASE_DECISIONS = ("zaim-q1", "zaim-q3")  # パスワードはボットに任せる／読み取りだけの同意はボットが押してよい
COPY_KIND = "password_copy"           # 銀行ごとの「パスワードの写しの了承」（方針の記録の kind）
STANDING_SCOPE = "次回基準"
OTP_AUTO_CHANNELS = ("sms_messages", "gmail_api")

# 権限の欄にあってはいけない語（1 つでもあれば押さない）。サイトの設定では足すことしかできない
FORBIDDEN_SCOPE_WORDS = (
    "振込", "振り込", "送金", "振替", "出金", "引出", "引き出", "支払", "払込", "決済", "資金移動",
    "登録の変更", "登録変更", "登録内容の変更", "解約",
    "購入", "売却", "売買", "注文", "申込", "申し込み",
    "transfer", "remit", "payment", "withdraw",
)

# 禁止の語（出金）を含むが、読み取りだけを指す複合語。禁止の語を探す前に、この並びだけを区切りに置き換える。
# 裸の「入出金」は入れない（「入出金の受付」のような自由文を通さないため）。実際の同意ページで見つけた読み取りの語だけを、
# 意図して 1 つずつ足す。許可リストとの完全一致は別に見るので、ここにあっても許可リストに無い項目は押さない
BENIGN_COMPOUNDS = ("入出金明細", "入出金履歴", "入出金照会")

STOP_REASONS = (
    "relink_menu_ambiguous",  # Zaim の再連携のメニューが 1 つに決まらない／「解除」「リセット」しか無い
    "url_blocked",            # 許可ホストの外・禁止パス（開く前に遮断）
    "unknown_screen",         # ログイン・同意のどちらとも判定できない（お知らせ・規約・追加の確認・メンテナンス）
    "form_ambiguous",         # 欄・ボタンが 1 つに決まらない
    "password_wrong",         # パスワードが違う（打ち直さない）
    "locked",                 # ロック
    "otp_unavailable",        # 確認コードが取れない
    "otp_again",              # 確認コードを 2 度求められた
    "scope_not_readonly",     # 権限が照会だけでない（許可リスト外の項目・禁止の語・項目が読めない）
    "terms_changed",          # 規約の文の指紋が確かめ済みの物と違う
    "agree_ambiguous",        # 同意ボタンが 1 つに決まらない
    "unknown_result",         # 同意を押した後の画面が判定できない（もう一度は押さない）
    "session_error",          # 画面を動かす側の例外（文は捨てる）
)
# 依頼の行の kind（relogin_requests の既存の語だけを使う。新しい語は足さない）
REQUEST_KIND = {"password_wrong": "password_wrong", "locked": "locked", "unknown_screen": "unknown_screen",
                "unknown_result": "unknown_screen"}

_TRUE = ("1", "true", "yes")
_DIGIT_RUN = re.compile(r"\d{4,}")
_OBS_ITEM_MAX = 200
_OBS_ITEMS_MAX = 50


class PolicyError(RuntimeError):
    """方針の記録が無い・読めない・形が違う（「了承なし」とは別に扱う）。"""


class ConsentSession(Protocol):
    """画面を動かす側（段6b で Playwright の実装を足す）。戻り値は画面の種類の語だけで、値は返さない。

    open_relink   Zaim の連携設定ページでその口座の再連携を開き、銀行のページへ移る。
                  ok / menu_ambiguous / destructive_only / blocked
    screen        今の画面: login / consent / それ以外（unknown・locked・wrong_password・maintenance など）
    login         番号とパスワードを 1 回だけ入れて進む。次の画面:
                  consent / otp_required / wrong_password / locked / form_ambiguous / blocked / unknown
    submit_otp    確認コードを 1 回だけ入れて進む。次の画面（login と同じ語）
    consent_page  同意ページの中身: scope_items（権限の項目の文）・scope_text（権限の欄の文）・terms_text（指紋を取る範囲の文）・
                  agree_count（見えている同意ボタンの数）・agree_labels・field_names
    press_agree   同意を 1 回だけ押す。returned（Zaim に戻った）/ それ以外（結果が分からない）
    close         ブラウザを閉じる
    """

    def open_relink(self) -> str: ...
    def screen(self) -> str: ...
    def login(self, values: dict[str, str], password: str) -> str: ...
    def submit_otp(self, code: str) -> str: ...
    def consent_page(self) -> dict[str, Any]: ...
    def press_agree(self) -> str: ...
    def close(self) -> None: ...


# ---------------------------------------------------------------- 同意ページの確かめ（純粋な関数）


def _norm(text: Any) -> str:
    """比べる前の整え: 全角半角をそろえ、空白を全部除く。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")))


def terms_fingerprint(text: Any) -> str:
    """同意ページの文の指紋（空白を除いた sha256）。文が空なら空文字（何とも一致しない）。"""
    body = re.sub(r"\s+", "", str(text or ""))
    return hashlib.sha256(body.encode("utf-8")).hexdigest() if body else ""


def forbidden_words(site: dict[str, Any]) -> tuple[str, ...]:
    extra = [str(w) for w in ((site.get("consent") or {}).get("forbidden_scope_words") or []) if str(w or "").strip()]
    return tuple(_norm(w).lower() for w in (*FORBIDDEN_SCOPE_WORDS, *extra))


def check_scope(site: dict[str, Any], page: dict[str, Any]) -> dict[str, Any]:
    """権限が読み取りだけか。項目が全部「読み取りの許可リスト」にあり、権限の欄に禁止の語が無い時だけ ok。

    項目が 1 つも読めない・許可リストが空の時も ok にしない（読み取りだけと確かめられないので押さない）。
    """
    consent = site.get("consent") or {}
    allow = {_norm(x) for x in (consent.get("scope_allowlist") or []) if _norm(x)}
    raw = page.get("scope_items")
    items = [_norm(x) for x in (raw if isinstance(raw, list) else []) if _norm(x)]
    off_list = sum(1 for it in items if it not in allow)
    haystack = (" ".join(items) + " " + _norm(page.get("scope_text"))).lower()
    for benign in BENIGN_COMPOUNDS:
        haystack = haystack.replace(benign, " ")  # 区切りを残す（前後の字がつながって禁止の語が消えたり出来たりしない）
    forbidden = any(w and w in haystack for w in forbidden_words(site))
    ok = bool(items) and bool(allow) and off_list == 0 and not forbidden
    return {"scope_items": len(items), "off_list": off_list, "forbidden": forbidden, "scope_ok": ok}


def check_consent_page(site: dict[str, Any], page: dict[str, Any]) -> dict[str, Any]:
    """同意を押す前の確かめ。reason: ok / scope_not_readonly / terms_changed（権限を先に見る）。値は含まない。"""
    res = check_scope(site, page)
    expected = str((site.get("consent") or {}).get("terms_fingerprint") or "").strip().lower()
    actual = terms_fingerprint(page.get("terms_text"))
    res["terms_match"] = bool(expected) and bool(actual) and actual == expected
    res["reason"] = "scope_not_readonly" if not res["scope_ok"] else ("ok" if res["terms_match"] else "terms_changed")
    return res


# ---------------------------------------------------------------- 方針の記録（本人が採用した基準）


def policy_path() -> Path:
    raw = os.environ.get(ENV_POLICY, "").strip()
    return Path(raw).expanduser() if raw else REPO / ".jarvis_state" / "zaim_auto_policy.private.json"


def load_policy(path: Path | None = None) -> dict[str, Any]:
    """方針の記録を読む。無い・読めない・形が違う時は PolicyError（「基準なし」と扱わない）。"""
    p = path or policy_path()
    if not p.exists():
        raise PolicyError("policy_missing")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as e:
        raise PolicyError("policy_unreadable") from e
    if not isinstance(data, dict) or not isinstance(data.get("decisions"), list):
        raise PolicyError("policy_shape")
    return data


def _decision_valid(d: dict[str, Any], today: date) -> bool:
    """有効で本人が採用した次回基準だけ。未判断・提案・見送り・取消・期限切れ・今回だけは基準にしない。"""
    if d.get("status") != "adopted" or d.get("revoked") is not False or d.get("scope") != STANDING_SCOPE:
        return False
    until = d.get("valid_until")
    if until in (None, ""):
        return True
    try:
        return date.fromisoformat(str(until)[:10]) >= today
    except ValueError:
        return False


def _latest(decisions: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    rows = list(decisions)
    return max(rows, key=lambda d: str(d.get("recorded_at") or "")) if rows else None


def policy_basis(policy: dict[str, Any], *, site_id: str, account_id: str, today: date) -> tuple[bool, list[str], str]:
    """このサイトで同意を試してよい基準があるか。戻り: (可否, 適用する decision_id, 理由の語)。

    要る物: 全体の答え（zaim-q1・zaim-q3）と、この口座の「パスワードの写しの了承」（kind=password_copy で、
    account がこの口座の id と同じ）。了承は口座ごと: site だけの記録・別の口座の記録は適用しない（同じサイトの
    別の口座が、隣の口座の了承で通らないように）。site も書いてある記録は、それがこのサイトの id と同じ時だけ。
    同じ事項が複数あれば記録日の新しい物だけを見る（取消・改定が勝つ）。
    """
    rows = [d for d in policy.get("decisions") or [] if isinstance(d, dict)]
    ids: list[str] = []
    for base in BASE_DECISIONS:
        d = _latest(x for x in rows if x.get("decision_id") == base)
        if d is None or not _decision_valid(d, today):
            return False, ids, "policy_base_missing"
        ids.append(base)
    copy = _latest(
        x for x in rows
        if x.get("kind") == COPY_KIND and account_id and x.get("account") == account_id
        and x.get("site") in (None, "", site_id)
    ) if account_id else None
    if copy is None or not _decision_valid(copy, today) or not str(copy.get("decision_id") or "").strip():
        return False, ids, "copy_not_approved"
    return True, [*ids, str(copy["decision_id"])], "ok"


# ---------------------------------------------------------------- Z09: 対象選び


def _env_on(env: dict[str, str], key: str) -> bool:
    return str(env.get(key, "")).strip().lower() in _TRUE


def kill_reason(env: dict[str, str] | None = None) -> str:
    """止めスイッチ・デバッグ出力。動かしてよければ空文字。"""
    e = os.environ if env is None else env
    if _env_on(e, ENV_DISABLE):
        return "disabled"
    if "pw:" in str(e.get("DEBUG", "")):
        return "debug_pw"  # Playwright の通信ログに入力した値が出るので動かさない
    return ""


def consent_fields(site: dict[str, Any]) -> list[str]:
    fields = (site.get("consent") or {}).get("fields")
    return [str(f.get("name")) for f in fields if isinstance(f, dict) and f.get("name")] if isinstance(fields, list) else []


def site_readiness(
    site_id: str,
    site: dict[str, Any],
    *,
    mode: str,
    backend: store.Backend | None = None,
    preflight: Callable[[str], tuple[bool, str]] = login_otp.preflight,
) -> dict[str, Any]:
    """サイトの設定・保管庫の欄の有無・確認コードの届く道（台帳や方針に依らない部分）。値は返さない。"""
    problems = sites_mod.validate_consent(site, mode=mode)
    fields: dict[str, bool] = {}
    store_error = ""
    for name in [*consent_fields(site), "password"]:
        try:
            fields[name] = store.exists(site_id, name, backend=backend)
        except store.CredentialStoreError:
            fields[name] = False
            store_error = "store_unreadable"  # 理由の種類だけ（例外の文は出さない）
    ch = str((site.get("otp") or {}).get("channel") or "none")
    if ch == "none":
        otp_ok, otp_why = True, "ok"
    elif ch in OTP_AUTO_CHANNELS:
        try:
            otp_ok, otp_why = preflight(ch)
        except Exception:
            otp_ok, otp_why = False, "preflight_error"
    else:
        otp_ok, otp_why = False, "otp_app_only"  # 銀行アプリの中のコードなどは自動の対象外
    return {
        "problems": problems, "fields": fields, "store_error": store_error,
        "otp": {"channel": ch, "ok": otp_ok, "reason": otp_why},
        "ready": not problems and not store_error and all(fields.values()) and otp_ok,
        "config_hash": site_run.config_hash(site),
    }


def evaluate_site(
    site_id: str,
    site: dict[str, Any],
    *,
    consent_ledger: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    roster_ids: set[str],
    now: datetime,
    marks: dict[str, Any] | None = None,
    backend: store.Backend | None = None,
    env: dict[str, str] | None = None,
    preflight: Callable[[str], tuple[bool, str]] = login_otp.preflight,
    policy_error: str = "",
) -> dict[str, Any]:
    """1 サイトについて、同意を試してよい条件を全部見る。外れた理由は reasons に全部入れる（先頭が主な理由）。"""
    consent = site.get("consent") if isinstance(site.get("consent"), dict) else {}
    aid = str(consent.get("account") or "").strip()
    reasons: list[str] = []
    decision_ids: list[str] = []

    kill = kill_reason(env)
    if kill:
        reasons.append(kill)
    if not aid or aid not in roster_ids:
        reasons.append("not_in_roster")

    entry = None
    mode = "human"
    if consent_ledger is None:
        reasons.append("consent_ledger_unreadable")
    else:
        entry = (consent_ledger.get("accounts") or {}).get(aid)
        if not isinstance(entry, dict):
            entry = None
            reasons.append("not_in_ledger")
        else:
            mode = str(entry.get("renew_mode") or "human")
    run_mode = mode if mode in sites_mod.CONSENT_MODES else "auto"  # 設定の確かめは厳しい側で
    ready = site_readiness(site_id, site, mode=run_mode, backend=backend, preflight=preflight)
    chash = ready["config_hash"]

    if entry is not None:
        if mode not in sites_mod.CONSENT_MODES:
            reasons.append(f"mode_{mode}" if mode in cl.MODES else "mode_unknown")
        broken = cl._when(entry.get("broken_since"))
        if broken is None:
            reasons.append("not_expired")  # 切れを観測した時だけ動く（期限の前の同意し直しはしない）
        else:
            pressed = cl._when(entry.get("bot_consent_at"))
            if mode in PRESS_MODES and pressed is not None and pressed >= broken:
                reasons.append("already_pressed")  # 1 つの止まりにつき、押すのは 1 回だけ
            if mode == "observe" and entry.get("observed_for") == entry.get("broken_since"):
                reasons.append("already_observed")
        if mode == "armed_once" and entry.get("armed_used"):
            reasons.append("armed_once_used")
        if mode == "auto" and entry.get("confirmed_config") != chash:
            reasons.append("config_changed")  # 確かめた時と設定が違う → 1回だけ本番からやり直し

    if policy is None:
        reasons.append(policy_error or "policy_unreadable")
    else:
        ok, decision_ids, why = policy_basis(policy, site_id=site_id, account_id=aid, today=now.astimezone(JST).date())
        if not ok:
            reasons.append(why)

    if ready["problems"]:
        reasons.append("config_incomplete")
    elif ((marks or {}).get(site_id) or {}).get("consent_dryrun_ok") != chash:
        reasons.append("dry_run_needed")
    if ready["store_error"]:
        reasons.append(ready["store_error"])
    elif not all(ready["fields"].values()):
        reasons.append("missing_info")
    if not ready["otp"]["ok"]:
        reasons.append("otp_app_only" if ready["otp"]["reason"] == "otp_app_only" else "otp_route_unready")

    dec = ledger.check(site_id, now=now, daily_limit=DAILY_LIMIT, enforce_night=True)
    if not dec.ok:
        reasons.append(dec.reason)  # stopped / global_off / night / daily_limit / ledger_unreadable

    return {
        "site": site_id, "account": aid, "mode": mode, "eligible": not reasons, "reason": reasons[0] if reasons else "",
        "reasons": reasons, "decision_ids": decision_ids if not reasons else [], "config_hash": chash,
        "problems": ready["problems"], "fields": ready["fields"], "otp": ready["otp"],
    }


def select_targets(
    sites: dict[str, dict[str, Any]],
    *,
    consent_ledger: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    roster_cfg: dict[str, Any],
    now: datetime,
    marks: dict[str, Any] | None = None,
    backend: store.Backend | None = None,
    env: dict[str, str] | None = None,
    preflight: Callable[[str], tuple[bool, str]] = login_otp.preflight,
    policy_error: str = "",
) -> list[dict[str, Any]]:
    """同意の設定（consent）があるサイトを全部見て、試してよいかと理由を返す。設定の無いサイトは出さない。"""
    roster_ids = {str(a.get("id")) for a in cl.link_targets(roster_cfg)}
    return [
        evaluate_site(sid, site, consent_ledger=consent_ledger, policy=policy, roster_ids=roster_ids, now=now, marks=marks,
                      backend=backend, env=env, preflight=preflight, policy_error=policy_error)
        for sid, site in sorted(sites.items()) if isinstance(site.get("consent"), dict)
    ]


# ---------------------------------------------------------------- 見るだけの回の記録（非公開・値なし）


def observe_path() -> Path:
    raw = os.environ.get(ENV_OBSERVE, "").strip()
    return Path(raw).expanduser() if raw else audit.state_dir() / "zaim_consent_observe.private.jsonl"


def _obs_text(text: Any, secrets: Iterable[str]) -> str:
    """記録に残す画面の文。入れた値は伏せ、数字が 4 桁以上続く所（番号に見える）も伏せる。"""
    s = unicodedata.normalize("NFKC", str(text or "")).strip()
    for sec in secrets:
        if sec and sec in s:
            s = s.replace(sec, "***")
    s = _DIGIT_RUN.sub("***", s)
    return s[:_OBS_ITEM_MAX]


def write_observation(
    site_id: str, account_id: str, page: dict[str, Any], check: dict[str, Any], *,
    run_id: str, now: datetime, secrets: Iterable[str] = (), path: Path | None = None,
) -> bool:
    """同意ページの構造（欄の名前・ボタンの文字・権限の文・文の指紋）を 1 行残す。規約の文そのものと値は残さない。"""
    sec = [s for s in secrets if s]

    def texts(key: str) -> list[str]:
        raw = page.get(key)
        return [_obs_text(x, sec) for x in (raw if isinstance(raw, list) else [])][:_OBS_ITEMS_MAX]

    row = {
        "at": now.astimezone(JST).strftime("%Y-%m-%dT%H:%M:%S%z"), "run_id": run_id, "site": site_id, "account": account_id,
        "field_names": texts("field_names"), "agree_labels": texts("agree_labels"),
        "agree_count": page.get("agree_count") if isinstance(page.get("agree_count"), int) else None,
        "scope_items": texts("scope_items"), "scope_text": _obs_text(page.get("scope_text"), sec),
        "terms_fingerprint": terms_fingerprint(page.get("terms_text")),
        "terms_chars": len(re.sub(r"\s+", "", str(page.get("terms_text") or ""))),
        "check": {k: check.get(k) for k in ("scope_items", "off_list", "forbidden", "scope_ok", "terms_match", "reason")},
    }
    p = path or observe_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        os.chmod(p, 0o600)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- Z10: 手順と止まる条件


def _quiet(fn: Callable[[], Any]) -> bool:
    """後始末の記録は 1 つ失敗しても残りを続ける（例外の文は捨てる）。"""
    try:
        fn()
        return True
    except Exception:
        return False


def renew_one(
    target: dict[str, Any],
    site: dict[str, Any],
    session: ConsentSession,
    *,
    consent_ledger: dict[str, Any],
    persist: Callable[[dict[str, Any]], None] | None = None,
    now: datetime | None = None,
    run_id: str = "",
    backend: store.Backend | None = None,
    request_store: Any = None,
    env: dict[str, str] | None = None,
    now_fn: Callable[[], float] = time.time,
    otp_fetcher: Callable[..., str | None] = login_otp.fetch_login_otp,
    link_log_path: Path | None = None,
    observation_path: Path | None = None,
) -> dict[str, Any]:
    """1 つの銀行の同意の更新を 1 回だけ試す。戻り値は値を含まない dict。

    status: renewed（同意を押して Zaim に戻った。成功の判定は台帳の --update）／observed（見るだけ・押していない）／
            stopped（reason つき・その銀行の自動を止めた）／unknown（押した後の結果が分からない・止めた）／
            blocked（何も開かずに見送り）／no_credentials
    target は select_targets の 1 件（eligible のもの）。persist は同意の台帳を保存する関数（失敗は例外）。
    """
    now = (now or datetime.now(JST)).astimezone(JST)
    run_id = run_id or audit.new_run_id("consent")
    site_id = str(target.get("site") or "")
    aid = str(target.get("account") or "")
    mode = str(target.get("mode") or "")
    label = str(site.get("label") or site_id)
    base = {"site": site_id, "account": aid, "mode": mode, "run_id": run_id, "pressed": False,
            "decision_ids": list(target.get("decision_ids") or [])}

    def save() -> bool:
        return persist is not None and _quiet(lambda: persist(consent_ledger))

    def blocked(why: str) -> dict[str, Any]:
        audit.record("consent_gate", run_id=run_id, site=site_id, step="Z09", actor="program", result="skipped", reason=why, mode=mode)
        return {**base, "status": "blocked", "reason": why}

    # ---- 開く前の確かめ（選んだ後に状況が変わっていないか。ここで外れたら何も開かない）
    entry = (consent_ledger.get("accounts") or {}).get(aid) if isinstance(consent_ledger, dict) else None
    if not target.get("eligible") or not base["decision_ids"]:
        return blocked("not_eligible")
    if mode not in sites_mod.CONSENT_MODES or not isinstance(entry, dict) or (entry.get("renew_mode") or "human") != mode:
        return blocked("mode_changed")
    if target.get("config_hash") != site_run.config_hash(site) or sites_mod.validate_consent(site, mode=mode):
        return blocked("config_changed")
    kill = kill_reason(env)
    if kill:
        return blocked(kill)
    dec = ledger.check(site_id, now=now, daily_limit=DAILY_LIMIT, enforce_night=True)
    if not dec.ok:
        return blocked(dec.reason)

    try:
        values = {name: store.read(site_id, name, backend=backend) for name in consent_fields(site)}
        password = store.read(site_id, "password", backend=backend)
    except store.CredentialStoreError:
        audit.record("credentials", run_id=run_id, site=site_id, step="Z10", actor="program", result="stopped", reason="missing_info")
        site_run._request(request_store, site_id, "missing_info", label, run_id)
        return {**base, "status": "no_credentials", "reason": "missing_info"}
    secrets = [*values.values(), password]

    if mode == "armed_once":  # 「1回だけ」の印を先に保存する。保存できなければ始めない
        if not cl.mark_armed_used(consent_ledger, aid, now, run_id=run_id) or not save():
            return blocked("ledger_unwritable")

    def stop(reason: str, *, status: str = "stopped") -> dict[str, Any]:
        _quiet(lambda: ledger.stop(site_id, reason, run_id=run_id, now=now))
        audit.record("consent_stopped", run_id=run_id, site=site_id, step="Z10s", actor="program", result="stopped", reason=reason, mode=mode)
        site_run._request(request_store, site_id, REQUEST_KIND.get(reason, "decision"), label, run_id)
        cl.record_bot_stop(consent_ledger, aid, reason, now, run_id=run_id)
        linklog.record(aid, "consent_renew", "expiry", reason, run_id=run_id, at=now, path=link_log_path)
        return {**base, "status": status, "reason": reason, "ledger_saved": save()}

    n = ledger.record_attempt(site_id, "consent_renew", run_id=run_id, now=now)  # 押す前に数える
    audit.record("consent_start", run_id=run_id, site=site_id, step="Z10", actor="program", result="ok", attempt_no=n, mode=mode,
                 criteria_id=",".join(base["decision_ids"]))  # 適用した基準（decision_id）を run に結ぶ
    pressing = False
    try:
        # 手1・2: Zaim の再連携を開き、銀行のページへ
        opened = session.open_relink()
        if opened != "ok":
            return stop({"menu_ambiguous": "relink_menu_ambiguous", "destructive_only": "relink_menu_ambiguous",
                         "blocked": "url_blocked"}.get(opened, "unknown_screen"))
        # 手3: 画面の判定
        screen = session.screen()
        # 手4: 番号とパスワードを 1 回だけ入れる（打ち直さない）
        if screen == "login":
            since = now_fn()
            screen = session.login(values, password)
            audit.record("consent_login", run_id=run_id, site=site_id, step="Z10", actor="program", result=screen)
            # 手5: 確認コードは、押した後に届いた 1 通を 1 回だけ
            if screen == "otp_required":
                otp = site.get("otp") or {}
                code = None
                try:
                    if str(otp.get("channel") or "none") in OTP_AUTO_CHANNELS:
                        code = otp_fetcher(otp_channel=str(otp["channel"]), sender_hint=str(otp.get("sender_hint") or ""),
                                           since_epoch=since, digits=otp.get("digits") or 6, timeout_sec=60)
                except Exception:
                    code = None
                audit.record("otp_fetch", run_id=run_id, site=site_id, step="Z10", actor="program", otp_obtained=bool(code),
                             otp_channel=str(otp.get("channel") or "none"))
                if not code:
                    return stop("otp_unavailable")
                audit.register_secret(code)
                secrets.append(code)
                screen = session.submit_otp(code)
                del code
                if screen == "otp_required":
                    return stop("otp_again")
        if screen in ("wrong_password", "locked", "form_ambiguous"):
            return stop("password_wrong" if screen == "wrong_password" else screen)
        if screen == "blocked":
            return stop("url_blocked")
        if screen != "consent":
            return stop("unknown_screen")

        # 手6: 同意ページの確かめ（押す前）
        page = session.consent_page()
        page = page if isinstance(page, dict) else {}
        chk = check_consent_page(site, page)
        audit.record("consent_page", run_id=run_id, site=site_id, step="Z10", actor="program", result=chk["reason"], mode=mode,
                     scope_items=chk["scope_items"], scope_ok=chk["scope_ok"], terms_match=chk["terms_match"])
        if mode == "observe":  # 見るだけ: 構造を残して、同意を押さずに閉じる
            wrote = write_observation(site_id, aid, page, chk, run_id=run_id, now=now, secrets=secrets, path=observation_path)
            entry["observed_for"] = entry.get("broken_since")
            cl._hist(entry, now, "observed", check=chk["reason"])
            linklog.record(aid, "consent_renew", "expiry", "observed", run_id=run_id, at=now, path=link_log_path)
            return {**base, "status": "observed", "check": chk["reason"], "scope_items": chk["scope_items"],
                    "scope_ok": chk["scope_ok"], "terms_match": chk["terms_match"], "observation_saved": wrote,
                    "ledger_saved": save()}
        if chk["reason"] != "ok":
            return stop(chk["reason"])
        if page.get("agree_count") != 1:
            return stop("agree_ambiguous")

        # 手7: 同意を押す（1 回だけ）。手8: Zaim に戻ったことを確かめる
        pressing = True
        after = session.press_agree()
        base["pressed"] = True
        if after != "returned":
            cl.record_bot_consent(consent_ledger, aid, now, run_id=run_id, config_hash=str(target.get("config_hash")), result="unknown")
            return stop("unknown_result", status="unknown")
        cl.record_bot_consent(consent_ledger, aid, now, run_id=run_id, config_hash=str(target.get("config_hash")), result="returned")
        audit.record("consent_agreed", run_id=run_id, site=site_id, step="Z10", actor="program", result="ok", mode=mode,
                     scope_items=chk["scope_items"], scope_ok=True, terms_match=True)
        linklog.record(aid, "consent_renew", "expiry", "renewed", run_id=run_id, at=now, path=link_log_path)
        return {**base, "status": "renewed", "scope_items": chk["scope_items"], "ledger_saved": save(),
                "note": "confirm_by_ledger_update"}  # 成功の判定は台帳の --update（注意文が消え、最終更新が進んだ時）
    except Exception:  # 画面を動かす側の例外。文には入力した値が混ざりうるので捨てる
        if pressing:
            base["pressed"] = True
            cl.record_bot_consent(consent_ledger, aid, now, run_id=run_id, config_hash=str(target.get("config_hash")), result="unknown")
            return stop("unknown_result", status="unknown")
        return stop("session_error")
    finally:
        _quiet(session.close)
        del values, password, secrets


# ---------------------------------------------------------------- dry-run（何も開かない）


def dry_run(
    sites: dict[str, dict[str, Any]],
    *,
    consent_ledger: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    roster_cfg: dict[str, Any],
    now: datetime | None = None,
    only_site: str = "",
    as_mode: str = "",
    backend: store.Backend | None = None,
    env: dict[str, str] | None = None,
    preflight: Callable[[str], tuple[bool, str]] = login_otp.preflight,
    policy_error: str = "",
) -> dict[str, Any]:
    """同意の更新を「今動かしたらどうなるか」だけを確かめる。ブラウザを開かない・何も押さない・値を取り出さない。

    サイトの設定・保管庫の欄の有無・確認コードの届く道がそろったサイトには「dry-run が通った」印（設定のハッシュ）を残す。
    印は、設定を変えると合わなくなる（変えたらもう一度 dry-run）。
    """
    now = (now or datetime.now(JST)).astimezone(JST)
    marks = site_run._load_marks()
    rows = []
    for sid, site in sorted(sites.items()):
        if not isinstance(site.get("consent"), dict) or (only_site and sid != only_site):
            continue
        aid = str(site["consent"].get("account") or "")
        entry = ((consent_ledger or {}).get("accounts") or {}).get(aid)
        mode = str((entry or {}).get("renew_mode") or "human") if isinstance(entry, dict) else "human"
        check_mode = mode if mode in sites_mod.CONSENT_MODES else (as_mode or "observe")
        ready = site_readiness(sid, site, mode=check_mode, backend=backend, preflight=preflight)
        if ready["ready"]:
            marks.setdefault(sid, {})["consent_dryrun_ok"] = ready["config_hash"]
            site_run._save_marks(marks)
        ev = evaluate_site(
            sid, site, consent_ledger=consent_ledger, policy=policy,
            roster_ids={str(a.get("id")) for a in cl.link_targets(roster_cfg)}, now=now, marks=marks, backend=backend,
            env=env, preflight=preflight, policy_error=policy_error,
        )
        audit.record("consent_dry_run", run_id="", site=sid, step="Z09", actor="program",
                     result="ok" if ev["eligible"] else "skipped", reason=ev["reason"], mode=check_mode)
        rows.append({
            "site": sid, "account": aid, "mode": mode, "checked_as": check_mode, "site_ready": ready["ready"],
            "problems": ready["problems"], "fields": ready["fields"], "otp": ready["otp"], "config_hash": ready["config_hash"],
            "would_run": ev["eligible"], "reasons": ev["reasons"], "decision_ids": ev["decision_ids"],
        })
    return {"dry_run": True, "opened_browser": False, "ops_allowed": list(sites_mod.ALLOWED_OPS), "sites": rows}


# ---------------------------------------------------------------- CLI（dry-run だけ）


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="何も開かずに確かめる（この段で使えるのはこれだけ）")
    ap.add_argument("--site", default="")
    ap.add_argument("--as-mode", default="", choices=("", *sites_mod.CONSENT_MODES),
                    help="台帳の renew_mode が human の時に、設定をどの動かし方で確かめるか（既定 observe）")
    args = ap.parse_args(argv)
    if not args.dry_run:
        # 本番の入口はまだ無い（段6b で、launchd の定時の中だけに足す。手で本番の引数を打つ運用にしない）
        print(json.dumps({"ok": False, "reason": "dry_run_only"}))
        return 2
    try:
        sites = sites_mod.load_sites()
    except sites_mod.SiteConfigError as e:
        print(json.dumps({"ok": False, "reason": str(e)}))
        return 1
    if args.site and not isinstance((sites.get(args.site) or {}).get("consent"), dict):
        print(json.dumps({"ok": False, "reason": "unknown_site_or_no_consent"}))
        return 1
    notes: dict[str, str] = {}
    try:
        consent_ledger: dict[str, Any] | None = cl.load_ledger()
    except cl.LedgerError:
        consent_ledger, notes["consent_ledger"] = None, "unreadable"
    policy_error = ""
    try:
        policy: dict[str, Any] | None = load_policy()
    except PolicyError as e:
        policy, policy_error = None, str(e)
        notes["policy"] = policy_error
    try:
        roster = cl._load_cfg()
    except Exception:
        roster, notes["roster"] = {}, "unreadable"
    res = dry_run(sites, consent_ledger=consent_ledger, policy=policy, roster_cfg=roster, only_site=args.site,
                  as_mode=args.as_mode, policy_error=policy_error)
    print(json.dumps({"ok": True, **res, "notes": notes}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
