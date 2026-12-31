#!/usr/bin/env python3
"""
Zaim 連携設定ページ（口座一覧）から、各口座の「最終更新」とエラー表示を読む（読み取り専用）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_zaim_online_accounts.py --fetch --headless
  ~/selenium_env/venv/bin/python scripts/jarvis_zaim_online_accounts.py --from-html <保存したHTML>
  ~/selenium_env/venv/bin/python scripts/jarvis_zaim_online_accounts.py --status

守ること:
- 画面を開いて読むだけ。「連携データを更新」など、押す操作は一切しない。
- ログインは既存の仕組み（zaim_budget_apply.ensure_logged_in・storage_state）。認証情報は出力しない。
- OTP・画像認証・追加認証の画面が出たら止める（status=auth_blocked）。
- 取った HTML は .jarvis_state/zaim_online_accounts/（非公開・gitignore 済み）にだけ置く。
- 結果は .jarvis_state/zaim_online_accounts.json。jarvis_zaim_bank_sync_check.py が読む。
- 口座設定ページ（/accounts）も開いて「非表示の口座」を読み、各口座の行に hidden を付ける（2026-12-08 アイテム366。
  松野さん決定: Zaim で非表示の口座は KPI の分母から外す）。読めなければ hidden を付けず、hidden_check に理由を残す。
  「ほか N 件」とまとまった連携は、先頭の口座が非表示でも他が表示中のことがあるので hidden にしない（hidden_partial）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
ZAIM_DIR = REPO / "215_kamiooya" / "C1_cursor" / "finance" / "zaim_budget_sync"
STATE_DIR = REPO / ".jarvis_state"
SNAPSHOT_PATH = STATE_DIR / "zaim_online_accounts.json"
HTML_DIR = STATE_DIR / "zaim_online_accounts"
ONLINE_URL = "https://zaim.net/online_accounts"
ACCOUNTS_URL = "https://zaim.net/accounts"
LOG_DIR = Path.home() / "Library" / "Logs" / "jarvis_zaim"
# CSV 週次・銀行更新と共有（同時 Playwright でセッション破壊しない）
PLAYWRIGHT_LOCK = LOG_DIR / "zaim_playwright.lock"

# 認証の壁（出たら止める。値は読まない）
AUTH_MARKERS = (
    "ワンタイム",
    "認証コード",
    "確認コード",
    "セキュリティコード",
    "画像認証",
    "追加認証",
    "本人確認",
)

# 注意文のうち「ログインし直しが要る」類
REAUTH_WORDS = ("ログイン", "再認証", "有効期限", "パスワード", "認証")

_UPDATED_RE = re.compile(
    r"最終更新[:：]\s*(\d{4})年(\d{1,2})月(\d{1,2})日\s+(\d{1,2}):(\d{2})(?::(\d{2}))?"
)
_CLASS_KEY_RE = re.compile(r"OnlineAccount(Summary|StatusBar)-module__([A-Za-z]+)___")
_VOID_TAGS = {"br", "img", "input", "meta", "link", "hr", "source", "wbr", "area", "base", "col"}


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def parse_updated(text: str) -> tuple[str | None, bool]:
    """『最終更新：2026年11月25日 09:51:49（自動取得非対応）』→ (JST の ISO, 自動取得非対応か)。"""
    m = _UPDATED_RE.search(text or "")
    if not m:
        return None, "自動取得非対応" in (text or "")
    y, mo, d, h, mi, s = m.groups()
    dt = datetime(int(y), int(mo), int(d), int(h), int(mi), int(s or 0), tzinfo=JST)
    return dt.strftime("%Y-%m-%dT%H:%M:%S%z"), "自動取得非対応" in (text or "")


class _Parser(HTMLParser):
    """口座行（td.name）ごとに、クラス名ごとの文字列を集める。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, str | None]] = []  # (tag, capture key)
        self.group: str | None = None
        self.cur: dict[str, str] | None = None
        self.cur_group: str | None = None
        self.rows: list[dict[str, Any]] = []
        self._buf: dict[int, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _VOID_TAGS:
            return
        cls = dict(attrs).get("class") or ""
        key = None
        m = _CLASS_KEY_RE.search(cls)
        if m:
            kind, name = m.groups()
            if kind == "Summary" and name == "name":
                self.cur = {}
                self.cur_group = self.group
            key = f"{kind}.{name}"
        self.stack.append((tag, key))
        if key:
            self._buf[len(self.stack)] = []

    def handle_data(self, data: str) -> None:
        for depth in self._buf:
            self._buf[depth].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS or not self.stack:
            return
        while self.stack and self.stack[-1][0] != tag:
            self._close_top()
        if self.stack:
            self._close_top()

    def _close_top(self) -> None:
        depth = len(self.stack)
        _tag, key = self.stack.pop()
        if not key:
            return
        text = re.sub(r"\s+", " ", "".join(self._buf.pop(depth, []))).strip()
        if key == "StatusBar.title":
            self.group = text or None
        elif key == "Summary.name":
            if self.cur is not None:
                self.rows.append({"_f": self.cur, "group": self.cur_group})
            self.cur = None
        elif key.startswith("Summary.") and self.cur is not None and text:
            name = key.split(".", 1)[1]
            # 同じ名前が複数回出るもの（faqLink 等）は先勝ち
            self.cur.setdefault(name, text)
            if name == "textMuted" and text.startswith("更新中"):
                self.cur["processing"] = "1"


def parse_online_accounts_html(html: str) -> list[dict[str, Any]]:
    """口座一覧の HTML → 口座ごとの dict。ページ構造が読めなければ空リスト。

    返す値: website（サービス名）, account（口座名）, last_updated（JST の ISO か None）,
    auto_unsupported, notice（エラー・注意の文言か None）, group（Zaim の更新区分）,
    periodic_only（『定期更新のみ』表示）, link_broken（『連携できない』表示）,
    processing（『更新中...』表示。注意文は前のまま残ることがある）。
    """
    p = _Parser()
    p.feed(html or "")
    p.close()
    out: list[dict[str, Any]] = []
    for r in p.rows:
        f = r["_f"]
        website = f.get("websiteName") or ""
        account = f.get("accountName") or ""
        if not website and not account:
            continue
        last_updated, auto_unsupported = parse_updated(f.get("textMuted") or "")
        out.append(
            {
                "website": website,
                "account": account,
                "last_updated": last_updated,
                "auto_unsupported": auto_unsupported,
                "notice": f.get("textNotice") or None,
                "group": r.get("group"),
                "periodic_only": "定期更新のみ" in (f.get("caution") or ""),
                "link_broken": "連携できない" in (f.get("faqLink") or ""),
                "processing": bool(f.get("processing")),
            }
        )
    return out


# ---- 口座設定ページ（表示・非表示）---------------------------------------------------

_ROW_FIRST_TD_RE = re.compile(r"<tr\b[^>]*>\s*<td\b[^>]*>(.*?)</td>", re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_GROUPED_RE = re.compile(r"ほか\s*\d+\s*件\s*$")
HIDDEN_SECTION_MARKER = 'id="hidden_categories"'


def _cell_text(raw: str) -> str:
    import html as _html

    return re.sub(r"\s+", " ", _html.unescape(_TAG_RE.sub(" ", raw))).strip()


def parse_accounts_visibility(html: str) -> dict[str, Any] | None:
    """口座設定ページ → {"visible": [...], "hidden": [...]}。非表示の欄が見つからなければ None（読めない）。"""
    if not html or HIDDEN_SECTION_MARKER not in html:
        return None
    head, tail = html.split(HIDDEN_SECTION_MARKER, 1)
    visible = [t for t in (_cell_text(m) for m in _ROW_FIRST_TD_RE.findall(head)) if t]
    hidden = [t for t in (_cell_text(m) for m in _ROW_FIRST_TD_RE.findall(tail)) if t]
    if not visible and not hidden:
        return None
    return {"visible": visible, "hidden": hidden}


def _name_hit(base: str, names: set[str]) -> bool:
    """正規化した名前の一致。口座設定ページは長い名前を「...」で切るので、その時は前方一致。"""
    if base in names:
        return True
    return any(n.endswith("...") and len(n) > 6 and base.startswith(n[:-3]) for n in names)


def apply_visibility(accounts: list[dict[str, Any]], vis: dict[str, Any] | None) -> dict[str, Any]:
    """連携の各行に hidden（True/False）を付ける。読めない時は何も付けず、理由を返す。

    非表示 = 先頭の口座名（「ほか N 件」を除く。口座名が無い連携はサービス名）が非表示の欄にあり、表示中の欄に無い。
    「ほか N 件」の連携は他の口座が表示中のことがあるので hidden=False・hidden_partial=True にとどめる。
    """
    if vis is None:
        return {"status": "unreadable", "reason": "口座設定ページの非表示の欄を読めなかった"}
    shown = {_norm_name(n) for n in vis.get("visible") or []}
    hidden = {_norm_name(n) for n in vis.get("hidden") or []}
    n_hidden = 0
    for a in accounts:
        name = str(a.get("account") or "").strip() or str(a.get("website") or "")
        grouped = bool(_GROUPED_RE.search(name))
        base = _norm_name(_GROUPED_RE.sub("", name))
        hit = bool(base) and _name_hit(base, hidden) and not _name_hit(base, shown)
        a["hidden"] = hit and not grouped
        a["hidden_partial"] = hit and grouped
        n_hidden += 1 if a["hidden"] else 0
    return {"status": "ok", "hidden_accounts": n_hidden, "hidden_names": len(hidden), "visible_names": len(shown)}


ACCOUNTS_HTML_NAME = "accounts_latest.html"


def ensure_visibility(snap: dict[str, Any], html_path: Path | None = None) -> dict[str, Any]:
    """写しに非表示の印が無い時（--from-html で書き直された等）、最後に保存した口座設定ページで補う。

    非表示の設定はめったに変わらないので、口座設定ページの取得時刻（ファイルの更新時刻）を添えて使う。
    ファイルも読めなければ、そのまま返す（KPI は「非表示は読めない」と出す）。"""
    if not snap or (snap.get("hidden_check") or {}).get("status") == "ok":
        return snap
    accounts = snap.get("accounts") or []
    path = html_path or (HTML_DIR / ACCOUNTS_HTML_NAME)
    if not accounts or not path.is_file():
        return snap
    try:
        vis = parse_accounts_visibility(path.read_text(encoding="utf-8"))
    except OSError:
        return snap
    check = apply_visibility(accounts, vis)
    if check.get("status") == "ok":
        at = datetime.fromtimestamp(path.stat().st_mtime, JST).strftime("%Y-%m-%dT%H:%M:%S%z")
        snap["hidden_check"] = {**check, "fetched_at": at, "source": "saved_accounts_page"}
    return snap


def _norm_name(s: str) -> str:
    """★・空白（全角含む）を除く。CSV 側の口座名と Zaim 画面の口座名の表記ゆれを吸収する。"""
    return re.sub(r"[★☆\s]+", "", s or "")


def match_online_account(
    needles: str | list[str], accounts: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """YAML の match / online_match に合う口座を一覧から探す。複数なら最終更新が新しいもの。

    口座名・サービス名のどちらかに、★と空白を除いた形で部分一致すれば採る。
    """
    if isinstance(needles, str):
        needles = [needles]
    keys = [_norm_name(n) for n in needles if n and _norm_name(n)]
    if not keys:
        return None
    hits = [
        a
        for a in accounts
        if any(k in _norm_name(a.get("account") or "") or k in _norm_name(a.get("website") or "") for k in keys)
    ]
    if not hits:
        return None
    hits.sort(key=lambda a: a.get("last_updated") or "", reverse=True)
    return hits[0]


def has_zaim_error(row: dict[str, Any]) -> bool:
    """Zaim 画面がエラー・要対応を示しているか（注意文・『連携できない』・『更新再開の操作待ち』）。"""
    return bool(row.get("notice")) or bool(row.get("link_broken")) or row.get("group") == "更新再開の操作待ち"


def is_reauth_notice(notice: str | None) -> bool:
    return bool(notice) and any(w in str(notice) for w in REAUTH_WORDS)


# ---- 手動更新だけの口座（自動取得非対応）------------------------------------------

# 更新のたびに画像認証が出るサービス。人が解く前提なので自動では押さない
MANUAL_CAPTCHA_SITES = ("モバイルSuica",)


def select_manual_only(
    accounts: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """『自動取得非対応』の口座を (更新を押す, 人へ回す) に分ける。

    画像認証が出るサービスと、画面に注意文が出ている口座（追加の入力・ログインし直し待ち）は押さない。
    """
    press: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    for a in accounts:
        if not a.get("auto_unsupported"):
            continue
        if any(w in (a.get("website") or "") for w in MANUAL_CAPTCHA_SITES):
            held.append({**a, "reason": "captcha_service"})
        elif a.get("notice"):
            held.append({**a, "reason": "notice"})
        else:
            press.append(a)
    return press, held


# ---- 先回りの更新（keepalive・アイテム822 段2・工程 Z04）--------------------------------

KEEPALIVE_DEFAULTS: dict[str, Any] = {
    "enabled": False,            # 有効にするのは、規約確認・--list の確認・1口座の確認の後（大佐の了承）
    "max_press_per_run": 6,      # 1回の実行で押す上限（古い順）
    "stop_after_no_progress": 3,  # 続けて進まなければ、その口座の先回りを止める
    "only_ids": [],              # 空でなければ、この id の口座だけ（1口座の確かめ用）
}
KEEPALIVE_COOLDOWN_HOURS = 20


def keepalive_settings(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """YAML の keepalive: を既定値に重ねる。型が違う値は既定のまま（安全側）。"""
    raw = (cfg or {}).get("keepalive")
    out = dict(KEEPALIVE_DEFAULTS)
    out["only_ids"] = []
    if not isinstance(raw, dict):
        return out
    if raw.get("enabled") is True:
        out["enabled"] = True
    for k in ("max_press_per_run", "stop_after_no_progress"):
        v = raw.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            out[k] = v
    ids = raw.get("only_ids")
    if isinstance(ids, list):
        out["only_ids"] = [str(i) for i in ids if str(i).strip()]
    return out


def match_online_rows(needles: str | list[str], accounts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """match_online_account と同じ当て方で、合う行を全部返す（先回りは「ちょうど1つ」の時だけ押すので件数が要る）。"""
    if isinstance(needles, str):
        needles = [needles]
    keys = [_norm_name(n) for n in needles if n and _norm_name(n)]
    if not keys:
        return []
    return [
        a
        for a in accounts
        if any(k in _norm_name(a.get("account") or "") or k in _norm_name(a.get("website") or "") for k in keys)
    ]


def _acc_needles(acc: dict[str, Any]) -> list[str]:
    n = acc.get("online_match") or acc.get("match") or []
    return [n] if isinstance(n, str) else [x for x in n if x]


def _parse_when(raw: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(raw).replace("+0900", "+09:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=JST)


def keepalive_cooldown_names(acc: dict[str, Any]) -> list[str]:
    """冷却（zaim_bank_auto.json の attempts）の名前。--from-stale と同じ名前（match）を先に、無ければ id。"""
    out = [str(acc.get("match") or "").strip(), str(acc.get("id") or "").strip()]
    return [n for n in out if n]


def in_keepalive_cooldown(
    auto_state: dict[str, Any], names: list[str], hours: float, now: datetime
) -> bool:
    attempts = (auto_state or {}).get("attempts") or {}
    for n in names:
        at = _parse_when((attempts.get(n) or {}).get("at"))
        if at is not None and now - at < timedelta(hours=max(1.0, float(hours))):
            return True
    return False


def select_keepalive(
    accounts: list[dict[str, Any]],
    cfg: dict[str, Any],
    now: datetime,
    auto_state: dict[str, Any] | None,
    *,
    gate: Callable[[str], str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """先回りで「連携データを更新」を押す口座を選ぶ（画面を開かずにテストできる純粋な関数）。

    accounts … 連携設定ページの行（parse_online_accounts_html の出力）。cfg … 名簿（非公開の上書き済み）。
    gate … 再ログイン台帳の判定（サイト id → 押してよければ ""、だめなら理由の語）。None なら見ない。
    戻り値は (押す, 押さない)。押す＝{"id","acc","row","age_days"}（古い順・上限まで）。
    押さない＝{"id","reason"}。名簿に keepalive_days がある口座だけを評価する（無い口座は対象の外で、何も返さない）。
    押す条件は全部: 対象の口座／写しの行がちょうど1つ／更新中でない／定期更新のみ・自動取得非対応でない／
    注意文・連携不可の表示なし／最終更新が keepalive_days 日以上前／冷却の外／台帳が可／question_auto の口座でない。
    """
    now = now.astimezone(JST) if now.tzinfo else now.replace(tzinfo=JST)
    st = keepalive_settings(cfg)
    cooldown_h = float((cfg or {}).get("auto_update_cooldown_hours") or KEEPALIVE_COOLDOWN_HOURS)
    question_ids = {str(q.get("id") or "") for q in (cfg or {}).get("question_auto") or [] if isinstance(q, dict)}
    only = set(st["only_ids"])
    cands: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    used_rows: set[tuple[str, str]] = set()

    def hold(aid: str, reason: str) -> None:
        held.append({"id": aid, "reason": reason})

    for acc in (cfg or {}).get("accounts") or []:
        if not isinstance(acc, dict) or acc.get("keepalive_days") in (None, ""):
            continue
        aid = str(acc.get("id") or "").strip()
        try:
            days = float(acc["keepalive_days"])
        except (TypeError, ValueError):
            days = 0.0
        if not aid or days <= 0 or acc.get("unlinkable") or is_automation_off(acc):
            hold(aid or "?", "not_target")
            continue
        if aid in question_ids:
            hold(aid, "question_site")
            continue
        if acc.get("_private_hold"):  # 同意し直し待ち（非公開の上書きの印）。同意が生きるまで押さない
            hold(aid, str(acc["_private_hold"]))
            continue
        if only and aid not in only:
            hold(aid, "not_allowed")
            continue
        rows = match_online_rows(_acc_needles(acc), accounts)
        if len(rows) != 1:
            hold(aid, "row_not_single")
            continue
        row = rows[0]
        rk = (row.get("website") or "", row.get("account") or "")
        if rk in used_rows:
            hold(aid, "row_shared")
            continue
        used_rows.add(rk)
        if row.get("processing"):
            hold(aid, "in_progress")
            continue
        if row.get("periodic_only"):
            hold(aid, "no_button")
            continue
        if row.get("auto_unsupported"):
            hold(aid, "manual_only")
            continue
        if has_zaim_error(row):
            hold(aid, "notice")
            continue
        last = _parse_when(row.get("last_updated"))
        if last is None:
            hold(aid, "no_last_updated")
            continue
        age = (now - last).total_seconds() / 86400
        if age < days:
            hold(aid, "fresh")
            continue
        if in_keepalive_cooldown(auto_state or {}, keepalive_cooldown_names(acc), cooldown_h, now):
            hold(aid, "cooldown")
            continue
        if gate is not None:
            why = gate(aid)
            if why:
                hold(aid, why)
                continue
        cands.append({"id": aid, "acc": acc, "row": row, "age_days": round(age, 1), "_last": last})
    cands.sort(key=lambda c: c["_last"])  # 古い順
    limit = int(st["max_press_per_run"])
    press = cands[:limit]
    for c in cands[limit:]:
        hold(c["id"], "over_limit")
    for c in press:
        c.pop("_last", None)
    return press, held


def keepalive_progress(
    auto_state: dict[str, Any] | None, outcomes: dict[str, str], *, day: str, stop_after: int
) -> tuple[dict[str, Any], list[str]]:
    """先回りの結果から、口座ごとの「続けて進まなかった回数」を更新する。

    outcomes … {口座 id: updated / pending / needs_human / no_menu}。updated で 0 に戻す。pending・no_menu は
    1日1回だけ数える（同じ日の2回目は数えない）。needs_human（注意文が出た）は数えない（同意の更新の持ち場）。
    stop_after 回に届いた口座は止める対象（戻り値の2つ目）にして、回数を 0 に戻す（人が解いた後に数え直す）。
    """
    auto = dict(auto_state or {})
    prog = {k: dict(v) for k, v in (auto.get("keepalive") or {}).items() if isinstance(v, dict)}
    stops: list[str] = []
    for aid, state in outcomes.items():
        row = prog.get(aid, {"no_progress": 0, "last_day": ""})
        if state == "updated":
            row = {"no_progress": 0, "last_day": day}
        elif state in ("pending", "no_menu") and row.get("last_day") != day:
            row = {"no_progress": int(row.get("no_progress") or 0) + 1, "last_day": day}
            if row["no_progress"] >= max(1, int(stop_after)):
                stops.append(aid)
                row = {"no_progress": 0, "last_day": day}
        prog[aid] = row
    auto["keepalive"] = prog
    return auto, stops


def manual_update_result(row: dict[str, Any] | None, *, started_at: str) -> str:
    """更新を押した後の画面の行 → updated / needs_human / pending。

    最終更新が押した時刻以降になった時だけ updated（押せたことを成功にしない）。
    """
    if not row:
        return "pending"
    if str(row.get("last_updated") or "") >= started_at:
        return "updated"
    if row.get("notice"):
        return "needs_human"
    return "pending"


# ---- 保存・読み込み ----------------------------------------------------------------


def build_snapshot(accounts: list[dict[str, Any]], *, fetched_at: str | None = None) -> dict[str, Any]:
    if not accounts:
        return {
            "status": "parse_empty",
            "fetched_at": fetched_at or now_iso(),
            "reason": "口座一覧を読めなかった（画面の作りが変わった可能性）",
            "accounts": [],
        }
    return {
        "status": "ok",
        "fetched_at": fetched_at or now_iso(),
        "accounts": accounts,
    }


def load_snapshot(path: Path = SNAPSHOT_PATH) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_snapshot(snap: dict[str, Any], path: Path = SNAPSHOT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def snapshot_usable(
    snap: dict[str, Any], *, max_age_days: float, now: datetime | None = None
) -> tuple[bool, str]:
    """スナップショットを判定に使ってよいか。使えない理由は短い語で返す。"""
    if not snap:
        return False, "未取得"
    if snap.get("status") != "ok":
        return False, str(snap.get("status") or "不明")
    fetched = snap.get("fetched_at")
    try:
        dt = datetime.fromisoformat(str(fetched).replace("+0900", "+09:00"))
    except ValueError:
        return False, "取得時刻が読めない"
    now = now or datetime.now(JST)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=JST)
    age = (now - dt).total_seconds() / 86400
    if age > max_age_days:
        return False, f"{int(age)}日前の取得（古い）"
    return True, "ok"


# ---- 実画面（読み取り専用）-----------------------------------------------------------


def acquire_playwright_lock(*, wait_sec: int = 0) -> bool:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + max(0, wait_sec)
    while True:
        try:
            os.mkdir(PLAYWRIGHT_LOCK)
            (PLAYWRIGHT_LOCK / "owner.txt").write_text(
                f"online_accounts pid={os.getpid()} at={now_iso()}\n", encoding="utf-8"
            )
            return True
        except FileExistsError:
            if time.time() >= deadline:
                return False
            time.sleep(2)


def release_playwright_lock() -> None:
    try:
        for p in PLAYWRIGHT_LOCK.iterdir():
            p.unlink(missing_ok=True)
    except Exception:
        pass
    try:
        PLAYWRIGHT_LOCK.rmdir()
    except Exception:
        pass


def describe_fetch_error(exc: BaseException) -> str:
    """失敗理由を summary に出せる短い日本語にする（型名だけ「Error」では原因が分からない）。"""
    msg = " ".join(str(exc).split())
    if "Executable doesn't exist" in msg or "playwright install" in msg:
        return "Playwright のブラウザ本体が古い（playwright install chromium が必要）"
    first = msg[:120]
    return f"{type(exc).__name__}: {first}" if first else type(exc).__name__


def fetch_html(*, headless: bool) -> tuple[str | None, dict[str, Any]]:
    """口座一覧を開いて HTML を返す。押す操作はしない。失敗時は (None, {status, reason})。
    続けて口座設定ページも開き、その HTML を info["accounts_html"] に入れる（取れなければ accounts_error）。"""
    sys.path.insert(0, str(ZAIM_DIR))
    import zaim_budget_apply as zaim  # noqa: E402
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        # 素の headless Chromium は id.kufu.jp に 403 で弾かれるので、CSV 取込みと同じ開き方をする
        browser, ctx, _ = zaim.open_browser_context(
            pw, headless=headless, connect_cdp=None, storage_state=zaim.STORAGE_STATE
        )
        try:
            page = ctx.new_page()
            try:
                zaim.ensure_logged_in(
                    page,
                    email=zaim.DEFAULT_LOGIN_EMAIL,
                    password=zaim.DEFAULT_LOGIN_PASSWORD,
                    google_email=zaim.DEFAULT_GOOGLE_EMAIL,
                    login_method="email",
                    manual=False,
                )
            except Exception as exc:
                if getattr(exc, "reason", None) == "captcha":
                    return None, {"status": "auth_blocked", "reason": "画像認証が出た（ここで止めた）"}
                if getattr(exc, "reason", None) == "http_403":
                    return None, {"status": "login_failed", "reason": "403 で止められた（繰り返さない）"}
                body = ""
                try:
                    body = page.inner_text("body", timeout=3000)
                except Exception:
                    pass
                if any(m in body for m in AUTH_MARKERS):
                    return None, {"status": "auth_blocked", "reason": "追加認証の画面が出た（ここで止めた）"}
                return None, {"status": "login_failed", "reason": type(exc).__name__}
            zaim.save_storage_state(ctx)
            page.goto(ONLINE_URL, wait_until="networkidle", timeout=90_000)
            page.wait_for_timeout(3000)
            if zaim.is_login_page(page):
                return None, {"status": "login_failed", "reason": "口座一覧でログイン画面に戻された"}
            html = page.content()
            info: dict[str, Any] = {"status": "ok"}
            try:  # 非表示の口座（読むだけ。「復元」「非表示にする」は押さない）
                page.goto(ACCOUNTS_URL, wait_until="networkidle", timeout=90_000)
                page.wait_for_timeout(2000)
                if zaim.is_login_page(page):
                    info["accounts_error"] = "口座設定でログイン画面に戻された"
                else:
                    info["accounts_html"] = page.content()
            except Exception as exc:
                info["accounts_error"] = describe_fetch_error(exc)
            return html, info
        finally:
            browser.close()


def cmd_fetch(args: argparse.Namespace) -> int:
    if not acquire_playwright_lock(wait_sec=args.lock_wait):
        snap = {
            "status": "lock_busy",
            "fetched_at": now_iso(),
            "reason": "別の Zaim 画面作業が実行中",
            "accounts": [],
        }
        # 前回の成功分は残す（ロック待ちで落ちただけで、前の結果を消さない）
        prev = load_snapshot()
        if prev.get("status") == "ok":
            print("# lock busy: 前回のスナップショットを残す", file=sys.stderr)
            print(json.dumps({"ok": False, "status": "lock_busy"}, ensure_ascii=False))
            return 4
        save_snapshot(snap)
        print(json.dumps({"ok": False, "status": "lock_busy"}, ensure_ascii=False))
        return 4
    try:
        html, info = fetch_html(headless=args.headless)
    except Exception as exc:  # Playwright の起動失敗など
        html, info = None, {"status": "fetch_error", "reason": describe_fetch_error(exc)}
    finally:
        release_playwright_lock()

    if html is None:
        # 取れなかった。前回の成功分は残し、失敗の事実だけ別に残す
        prev = load_snapshot()
        record = {**info, "fetched_at": now_iso(), "accounts": []}
        if prev.get("status") == "ok":
            prev["last_failed"] = {"at": record["fetched_at"], **info}
            save_snapshot(prev)
        else:
            save_snapshot(record)
        print(json.dumps({"ok": False, **info}, ensure_ascii=False))
        return 3 if info.get("status") == "auth_blocked" else 1

    HTML_DIR.mkdir(parents=True, exist_ok=True)
    (HTML_DIR / "online_accounts_latest.html").write_text(html, encoding="utf-8")
    accounts = parse_online_accounts_html(html)
    acc_html = info.get("accounts_html")
    if acc_html:
        (HTML_DIR / "accounts_latest.html").write_text(acc_html, encoding="utf-8")
    vis = parse_accounts_visibility(acc_html) if acc_html else None
    check = apply_visibility(accounts, vis)
    if not acc_html:
        check["reason"] = info.get("accounts_error") or check.get("reason")
    snap = build_snapshot(accounts)
    snap["hidden_check"] = {**check, "fetched_at": now_iso()}
    save_snapshot(snap)
    print(
        json.dumps(
            {"ok": snap["status"] == "ok", "status": snap["status"], "accounts": len(accounts)},
            ensure_ascii=False,
        )
    )
    return 0 if snap["status"] == "ok" else 1


def cmd_from_html(args: argparse.Namespace) -> int:
    html = Path(args.from_html).read_text(encoding="utf-8")
    accounts = parse_online_accounts_html(html)
    snap = build_snapshot(accounts)
    if args.accounts_html:
        vis = parse_accounts_visibility(Path(args.accounts_html).read_text(encoding="utf-8"))
        snap["hidden_check"] = {**apply_visibility(accounts, vis), "fetched_at": now_iso()}
    else:  # 指定が無ければ、最後に保存した口座設定ページで非表示を補う（非表示の印を落とさない）
        snap = ensure_visibility(snap)
    if args.write:
        save_snapshot(snap)
    print(
        json.dumps(
            {"ok": snap["status"] == "ok", "status": snap["status"], "accounts": len(accounts)},
            ensure_ascii=False,
        )
    )
    return 0 if snap["status"] == "ok" else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Zaim 口座一覧の最終更新・エラー表示を読む（読み取り専用）")
    ap.add_argument("--fetch", action="store_true", help="実画面を開いて読む（押す操作なし）")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--lock-wait", type=int, default=0, help="Playwright 共有ロック待ち秒")
    ap.add_argument("--from-html", default="", help="保存済み HTML を読む（画面を開かない）")
    ap.add_argument("--write", action="store_true", help="--from-html の結果を state に書く")
    ap.add_argument("--accounts-html", default="",
                    help="--from-html と一緒に読む口座設定ページ HTML（省略時は最後に保存した accounts_latest.html）")
    ap.add_argument("--status", action="store_true", help="保存済みの要約だけ表示（口座名は出さない）")
    args = ap.parse_args(argv)

    if args.status:
        snap = load_snapshot()
        print(
            json.dumps(
                {
                    "status": snap.get("status"),
                    "fetched_at": snap.get("fetched_at"),
                    "accounts": len(snap.get("accounts") or []),
                    "hidden_check": snap.get("hidden_check"),
                    "last_failed": snap.get("last_failed"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.from_html:
        return cmd_from_html(args)
    if args.fetch:
        return cmd_fetch(args)
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())


def is_automation_off(acc: dict[str, Any] | None) -> bool:
    """automation: off の判定。YAML では off が False として読まれるので、それも「オフ」とみなす。
    キー自体が無い（None）ときはオフではない。"""
    if not acc:
        return False
    v = acc.get("automation")
    if v is None:
        return False
    return v is False or str(v).strip().lower() in ("off", "false", "0", "no")
