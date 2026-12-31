#!/usr/bin/env python3
"""サイトごとの設定・URL ガード・パスワード生成（アイテム321 P4）。

  - 設定: config/relogin_sites.yaml（公開・型だけ）＋ .jarvis_state/relogin_sites.private.json（実値・非公開）
  - 検証: 足りない設定のサイトは動かさない（推測で補わない）
  - ガード: してよい操作は login_check / password_change / logout / consent_renew の 4 つだけ。許可ホスト以外・
    振込/送金などのパスを含む URL は開かない（Playwright の route で、サイトを開く前に遮断）
  - consent_renew（同意の更新・読み取りだけ。アイテム822 段6a）は設定の型と検証だけがここにある。手順は
    jarvis_zaim_consent_renew.py。銀行のページを開く実装はまだ無い（段6b）
  - パスワード生成: サイトの決まり（長さ・記号）に合う物をメモリの中だけで作る。値は返すだけでどこにも書かない
"""
from __future__ import annotations

import json
import re
import secrets
import string
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlparse

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_relogin_audit as audit  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config" / "relogin_sites.yaml"
ALLOWED_OPS = ("login_check", "password_change", "logout", "consent_renew")
CONSENT_MODES = ("observe", "armed_once", "auto")
_FIELD_NAME_RE = re.compile(r"^[a-z0-9_]{1,40}$")
_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")
LAYERS = ("L1", "L2", "L3", "L4")
DEFAULT_DAILY_LIMIT = 2

# 振込・送金・取引に当たる語（URL のパス・クエリを小文字・デコードして部分一致）。1 つでも含めば開かない
DEFAULT_FORBIDDEN = (
    "transfer", "remit", "furikomi", "soukin", "payment", "withdraw", "settle", "trade", "order",
    "振込", "送金", "出金", "引出", "取引", "注文", "決済", "資金移動",
)


class SiteConfigError(RuntimeError):
    pass


def _deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def private_path() -> Path:
    return audit.state_dir() / "relogin_sites.private.json"


def load_sites(path: Path | None = None, private: Path | None = None) -> dict[str, dict[str, Any]]:
    """id → 設定。非公開の上書きがあれば重ねる。読めない設定は例外（設定なしにはしない）。"""
    p = path or CONFIG
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        raise SiteConfigError("sites_config_unreadable") from e
    sites = {str(s["id"]): s for s in (raw.get("sites") or []) if isinstance(s, dict) and s.get("id")}
    pp = private or private_path()
    if pp.is_file():
        try:
            over = json.loads(pp.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise SiteConfigError("sites_private_unreadable") from e
        for sid, o in (over.get("sites", over) if isinstance(over, dict) else {}).items():
            if isinstance(o, dict):
                sites[sid] = _deep_merge(sites.get(sid, {"id": sid}), o)
    return sites


def _present(*vals: Any) -> bool:
    return all(str(v or "").strip() for v in vals)


def validate_site(site: dict[str, Any], *, op: str = "login_check") -> list[str]:
    """足りない設定の一覧（空なら動かしてよい）。推測で補わない。"""
    if op not in ALLOWED_OPS:
        return [f"op_not_allowed:{op}"]
    if op == "consent_renew":
        return validate_consent(site)
    problems: list[str] = []
    if str(site.get("layer") or "") not in LAYERS:
        problems.append("layer")
    hosts = [h for h in (site.get("allowed_hosts") or []) if str(h).strip()]
    if not hosts:
        problems.append("allowed_hosts")
    login = site.get("login") or {}
    markers = site.get("markers") or {}
    if op in ("login_check", "password_change"):
        if not _present(site.get("login_url")):
            problems.append("login_url")
        elif not url_allowed(site, str(site["login_url"]))[0]:
            problems.append("login_url_not_allowed")
        for k in ("username_selector", "password_selector", "submit_selector"):
            if not _present(login.get(k)):
                problems.append(f"login.{k}")
        if not _present(markers.get("success_selector")):
            problems.append("markers.success_selector")
        if not (markers.get("wrong_password") and markers.get("locked")):
            problems.append("markers.wrong_password/locked")  # 止める条件が分からない画面では始めない
    if op in ("login_check", "password_change", "logout"):
        if not (_present(login.get("logout_selector")) or _present(login.get("logout_text"))):
            problems.append("login.logout")
    if op == "password_change":
        pc = site.get("password_change") or {}
        if not pc.get("enabled"):
            problems.append("password_change.enabled")
        for k in ("current_selector", "new_selector", "confirm_selector", "submit_selector"):
            if not _present(pc.get(k)):
                problems.append(f"password_change.{k}")
        if not pc.get("success_text"):
            problems.append("password_change.success_text")
        if not markers.get("change_required"):
            problems.append("markers.change_required")
    problems.extend(_otp_problems(site))
    return problems


def _otp_problems(site: dict[str, Any]) -> list[str]:
    otp = site.get("otp") or {}
    if str(otp.get("channel") or "none") in ("sms_messages", "gmail_api"):
        if not _present(otp.get("sender_hint")) or not _present(otp.get("input_selector")) or not (
            _present(otp.get("submit_text")) or _present(otp.get("submit_selector"))
        ):
            return ["otp.form"]
    return []


def _texts(raw: Any) -> list[str]:
    return [str(x) for x in raw if str(x or "").strip()] if isinstance(raw, list) else []


def validate_consent(site: dict[str, Any], *, mode: str = "auto") -> list[str]:
    """同意の更新（consent_renew）に足りない設定の一覧（空なら動かしてよい）。推測で補わない。

    mode=observe（見るだけ）は、同意ページに着くまでの設定だけを求める。同意を押す mode（armed_once / auto）は、
    読み取りの許可リスト・規約の文の指紋・同意ボタンまで全部そろっていなければ動かさない。
    """
    if mode not in CONSENT_MODES:
        return [f"consent_mode_not_allowed:{mode}"]
    problems: list[str] = []
    if str(site.get("layer") or "") not in LAYERS:
        problems.append("layer")
    if not [h for h in (site.get("allowed_hosts") or []) if str(h).strip()]:
        problems.append("allowed_hosts")
    consent = site.get("consent")
    if not isinstance(consent, dict):
        return problems + ["consent"]
    login = site.get("login") or {}
    markers = site.get("markers") or {}
    if not _present(consent.get("account")):
        problems.append("consent.account")
    fields = consent.get("fields")
    ok_fields = isinstance(fields, list) and bool(fields) and all(
        isinstance(f, dict) and _FIELD_NAME_RE.match(str(f.get("name") or "")) and _present(f.get("selector"))
        and str(f.get("name")) != "password" for f in fields
    )
    if not ok_fields or len({str(f.get("name")) for f in fields}) != len(fields):
        problems.append("consent.fields")
    for k in ("password_selector", "submit_selector"):
        if not _present(login.get(k)):
            problems.append(f"login.{k}")
    if not (markers.get("wrong_password") and markers.get("locked")):
        problems.append("markers.wrong_password/locked")  # 止める条件が分からない画面では始めない
    for k in ("login_marker", "consent_marker"):
        if not _texts(consent.get(k)):
            problems.append(f"consent.{k}")
    for k in ("scope_selector", "terms_selector"):
        if not _present(consent.get(k)):
            problems.append(f"consent.{k}")
    if mode != "observe":
        if not _texts(consent.get("scope_allowlist")):
            problems.append("consent.scope_allowlist")
        if not _FINGERPRINT_RE.match(str(consent.get("terms_fingerprint") or "")):
            problems.append("consent.terms_fingerprint")
        if not _present(consent.get("agree_selector")):
            problems.append("consent.agree_selector")
    problems.extend(_otp_problems(site))
    return problems


def daily_limit(site: dict[str, Any]) -> int:
    try:
        return int((site.get("limits") or {}).get("daily_limit") or DEFAULT_DAILY_LIMIT)
    except (TypeError, ValueError):
        return DEFAULT_DAILY_LIMIT


# ---------------------------------------------------------------- URL ガード


def url_allowed(site: dict[str, Any], url: str) -> tuple[bool, str]:
    """開いてよい URL か。許可ホストの完全一致・https のみ・禁止パターン（既定＋サイト）を含まない。"""
    try:
        u = urlparse(url)
    except ValueError:
        return False, "bad_url"
    if u.scheme in ("about", "data", "blob") or url.startswith("about:"):
        return True, "internal"
    if u.scheme != "https":
        return False, "not_https"
    host = (u.hostname or "").lower()
    allowed = {str(h).strip().lower() for h in (site.get("allowed_hosts") or []) if str(h).strip()}
    if host not in allowed:
        return False, "host_not_allowed"
    target = unquote(f"{u.path}?{u.query}").lower()
    pats = [*DEFAULT_FORBIDDEN, *[str(p).lower() for p in (site.get("forbidden_path_patterns") or [])]]
    for p in pats:
        if p and p in target:
            return False, "forbidden_path"
    return True, "ok"


def install_route_guard(page, site: dict[str, Any], *, site_id: str, run_id: str = "") -> None:
    """ページ内のすべての通信を見て、許可外の移動（document/iframe）は開く前に遮断する。"""

    def handler(route, request) -> None:
        ok, why = url_allowed(site, request.url)
        if ok or request.resource_type not in ("document", "subdocument"):
            route.continue_()
            return
        audit.record("url_blocked", run_id=run_id, site=site_id, step="N05", actor="program", result="stopped", reason=why)
        route.abort()

    page.route("**/*", handler)


# ---------------------------------------------------------------- パスワード生成


def generate_password(policy: dict[str, Any] | None = None, *, rng: Any = secrets) -> str:
    """サイトの決まり（長さ・記号）に合う新しいパスワードをメモリの中だけで作る。"""
    p = policy or {}
    lo = max(8, int(p.get("min_length") or 12))
    hi = max(lo, int(p.get("max_length") or 20))
    symbols = str(p.get("symbols") or "")
    n = min(hi, max(lo, 16))
    pools = [string.ascii_lowercase, string.ascii_uppercase, string.digits] + ([symbols] if symbols else [])
    chars = [rng.choice(pool) for pool in pools]  # 各種類を最低 1 つ
    allchars = "".join(pools)
    chars += [rng.choice(allchars) for _ in range(n - len(chars))]
    for i in range(len(chars) - 1, 0, -1):  # 並びを混ぜる
        j = rng.randbelow(i + 1)
        chars[i], chars[j] = chars[j], chars[i]
    pw = "".join(chars)
    audit.register_secret(pw)
    return pw


def text_has(body: str, needles: list[str] | None) -> bool:
    return any(str(n) and str(n) in body for n in (needles or []))


Classifier = Callable[[str, bool], str]


def classify_screen(body: str, *, markers: dict[str, Any], success_visible: bool) -> str:
    """表示の文から画面を仕分ける。止める条件を先に見る。どれにも当たらなければ unknown（押さずに止める）。

    locked > wrong_password > maintenance > change_required > otp_required > success > unknown
    """
    for key in ("locked", "wrong_password", "maintenance", "change_required", "otp_required"):
        if text_has(body, markers.get(key)):
            return key
    return "success" if success_visible else "unknown"
