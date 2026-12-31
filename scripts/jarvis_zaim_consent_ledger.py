#!/usr/bin/env python3
"""Zaim 連携の「同意の台帳」（アイテム822 段3・2026-12-31 松野さん D8）。

API 銀行の連携は、同意の期限が切れると止まる。いつ同意し、いつ切れそうか、次に誰が更新するかを口座ごとに持つ。
銀行サイトは開かない。Zaim の連携設定ページの写し（jarvis_zaim_online_accounts.py --fetch の結果）と、
ボットの行動の記録（jarvis_zaim_link_log.py）を読むだけ。

使い方:
  --status              台帳の中身を口座の id・日付・残り日数だけで表示する（読むだけ）
  --update              写しを読んで台帳を更新する（切れの観測・復旧の観測・延長型の最後の更新）。--seed で初期値も入れる
  --notify              手動の銀行で、期限が14日以内になった口座を Todoist に1件起票する（--dry-run は組み立てだけ）
  --morning-lines       朝のまとめに出す行を表示する（--post で Slack #ai-hub へ。届いた時だけ「出した」と記録）
  --mark-owner ID       松野さんが同意を更新したと伝えた時だけ記録する（--date YYYY-MM-DD。既定は今日）
  --set-mode ID MODE    次の更新を誰がするか（human／observe／armed_once／auto／stopped）。移り変わりは決めた順だけ

ボットの同意（段6・jarvis_zaim_consent_renew.py から呼ばれる。CLI からは書けない）:
  record_bot_consent  同意を押した時刻・run・設定のハッシュを残す（同意日は動かさない）
  record_bot_stop     止まった時に renew_mode を stopped にし、理由の語を残す
  --update（observe） 注意文が消えて最終更新が進んだのを見た時に、はじめて granted_by=bot。armed_once はその時だけ auto に上がる

台帳の場所: .jarvis_state/zaim_consent_ledger.private.json（環境変数 JARVIS_ZAIM_CONSENT_LEDGER で差し替え）。
初期値（seed）: .jarvis_state/zaim_consent_seed.private.json（JARVIS_ZAIM_CONSENT_SEED）。どちらも公開リポに入れない。
口座は名簿（config/zaim_bank_sync_watch.yaml）の id で持ち、口座名・番号・金額・人名は台帳にもログにも書かない。

期限の決め方（推測で延ばさない）:
  1. 画面や規約で確かめた期限（expires_at・基準 screen/terms）
  2. 延長型（rolling）は「最後の更新成功＋日数」
  3. 非延長型は「最終同意日＋日数」。日数が分からなければ90日を仮に置いて基準を「推定」とする（観測した寿命があれば短い方）
  4. 最終同意日が分からなければ「未確認」（期限を作らない）

終了コード: 0=正常／2=台帳が読めない・書けない（作り直さない）／3=起票などの外部操作が失敗。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jarvis_zaim_link_log as linklog  # noqa: E402
import jarvis_zaim_online_accounts as zonline  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
STATE_DIR = REPO / ".jarvis_state"
ENV_LEDGER = "JARVIS_ZAIM_CONSENT_LEDGER"
ENV_SEED = "JARVIS_ZAIM_CONSENT_SEED"
CFG_PATH = REPO / "config" / "zaim_bank_sync_watch.yaml"

ESTIMATE_DAYS = 90        # 日数が分からない時の仮の期限（D8）
NOTICE_DAYS = 14          # 手動の銀行は期限のこの日数前に Todoist で知らせる
TODO_LEAD_DAYS = 7        # Todoist の期日は期限のこの日数前（過ぎていれば今日）
ROLLING_WARN_DAYS = 2     # 延長型は残りがこの日数以下になったら朝の行に出す
BOT_CONFIRM_HOURS = 24    # ボットが同意してから、この時間内に更新が通った時だけ「ボットが更新した」と数える
HISTORY_KEEP = 40
REPORTED_KEEP = 60

MODES = ("human", "observe", "armed_once", "auto", "stopped")
# 次の更新を誰がするかの移り変わり（段6で使う。今は人の手→見るだけ→1回だけ→自動の順にしか進めず、止めはどこからでも）
MODE_NEXT = {
    "human": ("observe", "stopped"),
    "observe": ("human", "armed_once", "stopped"),
    "armed_once": ("human", "observe", "auto", "stopped"),
    "auto": ("human", "stopped"),
    "stopped": ("human",),
}
BASES = ("screen", "terms", "estimated", "unknown")
BASIS_LABEL = {"screen": "画面で確認", "terms": "規定", "estimated": "推定", "unknown": "未確認"}
SEED_FIELDS = (
    "granted_at", "granted_by", "granted_basis", "consent_days", "consent_days_basis", "rolling",
    "last_ok_at", "expires_at", "expires_basis", "renew_mode", "hints", "display", "broken_since",
)
_DIGITS_RE = re.compile(r"\d{6,}")


class LedgerError(Exception):
    """台帳が読めない・書けない（作り直さずに止める）。"""


# ---------------------------------------------------------------- 場所・読み書き


def ledger_path() -> Path:
    raw = os.environ.get(ENV_LEDGER, "").strip()
    return Path(raw).expanduser() if raw else STATE_DIR / "zaim_consent_ledger.private.json"


def seed_path() -> Path:
    raw = os.environ.get(ENV_SEED, "").strip()
    return Path(raw).expanduser() if raw else STATE_DIR / "zaim_consent_seed.private.json"


def empty_ledger() -> Dict[str, Any]:
    return {"version": 1, "updated_at": None, "accounts": {}, "reported_days": []}


def load_ledger(path: Optional[Path] = None) -> Dict[str, Any]:
    """台帳を読む。ファイルが無ければ空。あっても読めない・形が違う時は LedgerError（作り直さない）。"""
    p = path or ledger_path()
    if not p.exists():
        return empty_ledger()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as e:
        raise LedgerError(f"ledger_unreadable:{type(e).__name__}")
    if not isinstance(data, dict) or not isinstance(data.get("accounts"), dict):
        raise LedgerError("ledger_shape")
    data.setdefault("version", 1)
    data.setdefault("reported_days", [])
    return data


def save_ledger(data: Dict[str, Any], path: Optional[Path] = None, *, now: Optional[datetime] = None) -> None:
    p = path or ledger_path()
    data["updated_at"] = (now or datetime.now(JST)).strftime("%Y-%m-%dT%H:%M:%S%z")
    tmp = p.with_name(p.name + ".tmp")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except OSError as e:
        raise LedgerError(f"ledger_unwritable:{type(e).__name__}")


def load_seed(path: Optional[Path] = None) -> Dict[str, Any]:
    p = path or seed_path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------- 日付


def _day(raw: Any) -> Optional[date]:
    if isinstance(raw, datetime):
        return raw.astimezone(JST).date() if raw.tzinfo else raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _when(raw: Any) -> Optional[datetime]:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("+0900", "+09:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=JST)


def _iso_day(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


def _stamp(now: datetime) -> str:
    return now.astimezone(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


# ---------------------------------------------------------------- 名簿との結び付け


def link_targets(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """台帳の対象 = 名簿で link_method: api の口座（連携不可・consent_track: false の物は除く）。"""
    out = []
    for a in (cfg or {}).get("accounts") or []:
        if not isinstance(a, dict) or a.get("unlinkable"):
            continue
        aid = str(a.get("id") or "").strip()
        if aid and str(a.get("link_method") or "") == "api" and a.get("consent_track") is not False:
            out.append(a)
    return out


def _needles(acc: Dict[str, Any]) -> List[str]:
    n = acc.get("online_match") or acc.get("match") or []
    return [n] if isinstance(n, str) else [x for x in n if x]


def display_name(acc: Optional[Dict[str, Any]], entry: Optional[Dict[str, Any]] = None) -> str:
    """知らせに出す呼び名。名簿の汎用ラベル（人名は入れない）。"""
    label = str((acc or {}).get("label") or "").strip()
    return label or str((entry or {}).get("account_id") or "口座")


def new_entry(acc: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "method": "api",
        "consent_days": acc.get("consent_days") if isinstance(acc.get("consent_days"), int) else None,
        "consent_days_basis": "terms" if isinstance(acc.get("consent_days"), int) else "unknown",
        "rolling": bool(acc.get("consent_rolling")),
        "granted_at": None, "granted_by": "unknown", "granted_basis": "unknown",
        "last_ok_at": None, "expires_at": None, "expires_basis": "unknown",
        "renew_mode": "human",
        "broken_since": None, "broken_notified_for": None,
        "lifetimes": [], "notified_for": None, "notified_cycle": None, "todoist_task_id": None,
        "recovered_comment_for": None, "morning_reported": [], "history": [],
    }


def ensure_entry(ledger: Dict[str, Any], acc: Dict[str, Any]) -> Dict[str, Any]:
    aid = str(acc.get("id"))
    e = ledger["accounts"].get(aid)
    if not isinstance(e, dict):
        e = new_entry(acc)
        ledger["accounts"][aid] = e
    base = new_entry(acc)
    for k, v in base.items():
        e.setdefault(k, v)
    # 名簿に日数が書いてあれば、台帳に無い時だけ入れる（台帳に本人が確かめた値があればそれを優先）
    if e.get("consent_days") is None and isinstance(acc.get("consent_days"), int):
        e["consent_days"], e["consent_days_basis"] = acc["consent_days"], "terms"
    if "consent_rolling" in acc and not e.get("_rolling_set"):
        e["rolling"] = bool(acc.get("consent_rolling"))
    return e


def _hist(e: Dict[str, Any], now: datetime, event: str, **extra: Any) -> None:
    item = {"at": _stamp(now), "event": event}
    item.update({k: v for k, v in extra.items() if v is not None})
    e["history"] = (e.get("history") or [])[-(HISTORY_KEEP - 1):] + [item]


def _safe_hints(raw: Any) -> List[str]:
    """Todoist に書いてよい手がかり（店番号・支店名・1Password の項目名）。数字が長く続く物（口座番号・契約番号）は捨てる。"""
    out = []
    for h in raw if isinstance(raw, list) else []:
        t = str(h).strip()
        if t and not _DIGITS_RE.search(t) and len(t) <= 60:
            out.append(t)
    return out[:5]


# ---------------------------------------------------------------- seed（初期値）


def apply_seed(ledger: Dict[str, Any], seed: Dict[str, Any], cfg: Dict[str, Any], now: datetime) -> List[str]:
    """seed の値を、まだ seed を入れていない口座にだけ入れる。台帳に値がある項目は上書きしない。"""
    done = []
    by_id = {str(a.get("id")): a for a in link_targets(cfg)}
    for aid, s in (seed.get("accounts") or {}).items():
        acc = by_id.get(str(aid))
        if acc is None or not isinstance(s, dict):
            continue
        e = ensure_entry(ledger, acc)
        if e.get("seeded"):
            continue
        for k in SEED_FIELDS:
            if k not in s:
                continue
            if k in ("hints",):
                e[k] = _safe_hints(s[k])
            elif k == "renew_mode":
                if s[k] in MODES:
                    e[k] = s[k]
            elif k == "rolling":
                e[k], e["_rolling_set"] = bool(s[k]), True
            elif e.get(k) in (None, "unknown", [], "") or k in ("granted_by", "granted_basis"):
                e[k] = s[k]
        e["seeded"] = True
        _hist(e, now, "seeded")
        done.append(str(aid))
    return done


# ---------------------------------------------------------------- 期限


def expiry(e: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """期限・基準・残り日数。分からない物は None/unknown（推測で延ばさない）。"""
    today = now.astimezone(JST).date()
    cd = e.get("consent_days") if isinstance(e.get("consent_days"), int) and e.get("consent_days") > 0 else None
    exp: Optional[date] = None
    basis = "unknown"
    if e.get("rolling"):
        last = _day(e.get("last_ok_at"))
        if cd and last:
            exp = last + timedelta(days=cd)
            basis = e.get("consent_days_basis") if e.get("consent_days_basis") in ("screen", "terms") else "terms"
    else:
        explicit = _day(e.get("expires_at"))
        if explicit and e.get("expires_basis") in ("screen", "terms"):
            exp, basis = explicit, str(e.get("expires_basis"))
        else:
            granted = _day(e.get("granted_at"))
            if granted:
                if cd:
                    exp = granted + timedelta(days=cd)
                    basis = e.get("consent_days_basis") if e.get("consent_days_basis") in ("screen", "terms") else "terms"
                else:
                    lifetimes = [int(x) for x in e.get("lifetimes") or [] if isinstance(x, int) and x > 0]
                    exp = granted + timedelta(days=min([ESTIMATE_DAYS] + lifetimes))
                    basis = "estimated"
    return {
        "expires_at": _iso_day(exp), "basis": basis,
        "days_left": (exp - today).days if exp else None,
        "renew_mode": e.get("renew_mode") or "human", "rolling": bool(e.get("rolling")),
    }


def view(e: Dict[str, Any], now: datetime) -> Optional[Dict[str, Any]]:
    """KPI の画面用（ZaimConsent）。期限が分からなければ None（「不明」＝測っていない）。"""
    x = expiry(e, now)
    if not x["expires_at"]:
        return None
    return {"expires_at": x["expires_at"], "days_left": x["days_left"], "basis": x["basis"], "renew_mode": x["renew_mode"]}


def kpi_numbers(ledger: Optional[Dict[str, Any]], cfg: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """KPI の consent_due / consent_due_human / consent_unknown。台帳が読めない時は None（0件と書かない）。"""
    if ledger is None:
        return {"consent_due": None, "consent_due_human": None, "consent_unknown": None}
    due = due_h = unk = 0
    for acc in link_targets(cfg):
        e = ledger["accounts"].get(str(acc["id"]))
        x = expiry(e, now) if isinstance(e, dict) else None
        if not x or not x["expires_at"]:
            unk += 1
            continue
        if x["days_left"] is not None and x["days_left"] <= NOTICE_DAYS:
            due += 1
            if x["renew_mode"] == "human":
                due_h += 1
    return {"consent_due": due, "consent_due_human": due_h, "consent_unknown": unk}


# ---------------------------------------------------------------- 写しから台帳を更新する


def _is_break(row: Dict[str, Any]) -> bool:
    if not zonline.has_zaim_error(row):
        return False
    return bool(
        zonline.is_reauth_notice(row.get("notice")) or row.get("group") == "更新再開の操作待ち" or row.get("link_broken")
    )


def _within(at: Optional[datetime], start: datetime, end: datetime) -> bool:
    """at（ボットが同意した時刻）が start（止まりを見た時）〜end（復旧後の最終更新）の間で、end の直前か。

    画面の最終更新は分までなので、終わりの側は秒を切り捨てて比べる。ボットが押してから BOT_CONFIRM_HOURS を
    過ぎて通った更新は、ボットの成果と数えない（その間に人が直したかもしれない。推測で bot にしない）。
    """
    if not at or at < start or at.replace(second=0, microsecond=0) > end:
        return False
    return end - at <= timedelta(hours=BOT_CONFIRM_HOURS)


def _bot_renewed_between(acts: Optional[List[Dict[str, Any]]], key: str, start: datetime, end: datetime) -> bool:
    for a in acts or []:
        if str(a.get("key")) != key or a.get("action") != "consent_renew" or not linklog.is_success(a):
            continue
        if _within(_when(a.get("at")), start, end):
            return True
    return False


def _bot_pressed_between(e: Dict[str, Any], start: datetime, end: datetime) -> bool:
    """台帳そのものに残した「ボットが同意を押した」時刻（record_bot_consent）が、止まり〜復旧の間にあるか。"""
    return _within(_when(e.get("bot_consent_at")), start, end)


def observe(
    ledger: Dict[str, Any],
    snap: Dict[str, Any],
    cfg: Dict[str, Any],
    acts: Optional[List[Dict[str, Any]]],
    now: datetime,
) -> List[Dict[str, Any]]:
    """画面の写しから、切れ・復旧・最後の更新を台帳に写す。返り値は起きた出来事（口座の id と種類だけ）。"""
    events: List[Dict[str, Any]] = []
    rows = snap.get("accounts") or []
    fetched = _when(snap.get("fetched_at")) or now
    for acc in link_targets(cfg):
        aid = str(acc["id"])
        e = ensure_entry(ledger, acc)
        needles = _needles(acc)
        hits = zonline.match_online_rows(needles, rows) if needles else []
        if len(hits) != 1:
            e["screen"] = "unmatched" if not hits else "shared"
            continue
        row = hits[0]
        e["screen"] = "seen"
        updated = _when(row.get("last_updated"))
        if _is_break(row):
            if not e.get("broken_since"):
                e["broken_since"] = _stamp(fetched)
                _hist(e, now, "broken_seen")
                events.append({"id": aid, "event": "broken"})
            continue
        if zonline.has_zaim_error(row) or updated is None:
            continue  # 同意切れではない不具合・更新日時が読めない: 何も変えない
        if e.get("rolling"):
            last = _when(e.get("last_ok_at"))
            if last is None or updated > last:
                e["last_ok_at"] = _stamp(updated)
        broken_at = _when(e.get("broken_since"))
        if broken_at and updated >= broken_at:
            # 復旧: 同意の日は「止まりを見たあとに更新が通った日」。誰がしたかは行動の記録に成功があれば bot、無ければ不明
            prev = _day(e.get("granted_at"))
            if prev and e.get("granted_basis") != "unknown":
                life = (broken_at.astimezone(JST).date() - prev).days
                if life > 0:
                    e["lifetimes"] = (e.get("lifetimes") or [])[-4:] + [life]
            by_bot = _bot_renewed_between(acts, aid, broken_at, updated) or _bot_pressed_between(e, broken_at, updated)
            e.update({
                "granted_at": _iso_day(updated.astimezone(JST).date()),
                "granted_by": "bot" if by_bot else "unknown",
                "granted_basis": "bot" if by_bot else "observed",
                "expires_at": None, "expires_basis": "unknown",
                "broken_since": None, "broken_notified_for": None,
                "notified_for": None,
            })
            if e.get("rolling"):
                e["last_ok_at"] = _stamp(updated)
            _hist(e, now, "recovered", by=e["granted_by"])
            if by_bot:
                # Z11: 「同意を押した」だけでは成功にしない。注意文が消えて最終更新が進んだ今、はじめて確かめ済みにする
                e["bot_confirmed_at"] = _stamp(now)
                e["confirmed_config"] = e.get("bot_consent_config")
                if (e.get("renew_mode") or "human") == "armed_once":
                    e["renew_mode"] = "auto"  # 1回だけ本番が確かめられた → 定時で自動
                    _hist(e, now, "mode", frm="armed_once", to="auto")
                    e["armed_used"] = None
            events.append({"id": aid, "event": "recovered", "by": e["granted_by"]})
    return events


# ---------------------------------------------------------------- ボットの同意（段6・工程 Z10 から呼ぶ）


def mark_armed_used(ledger: Dict[str, Any], aid: str, now: datetime, *, run_id: str = "") -> bool:
    """「1回だけ本番」を使った印。押す前に付ける（付けたら、確かめが済むまで2度目は動かない）。"""
    e = ledger["accounts"].get(aid)
    if not isinstance(e, dict) or (e.get("renew_mode") or "human") != "armed_once" or e.get("armed_used"):
        return False
    e["armed_used"] = _stamp(now)
    _hist(e, now, "armed_used", run_id=str(run_id)[:60] or None)
    return True


def record_bot_consent(
    ledger: Dict[str, Any], aid: str, now: datetime, *, run_id: str = "", config_hash: str = "", result: str = "returned"
) -> bool:
    """ボットが同意ボタンを押したことを残す（値なし: 時刻・run・設定のハッシュ・結果の語だけ）。

    ここでは同意日（granted_at）を動かさない。成功の判定は observe（Z11）で、注意文が消えて最終更新が進んだ時に
    granted_by=bot にする。押した後の結果が分からない時（result=unknown）も「押した」事実は残す。
    """
    e = ledger["accounts"].get(aid)
    if not isinstance(e, dict):
        return False
    res = result if result in ("returned", "unknown") else "unknown"
    e.update({
        "bot_consent_at": _stamp(now), "bot_consent_run": str(run_id)[:60],
        "bot_consent_config": str(config_hash)[:32], "bot_consent_result": res, "bot_confirmed_at": None,
    })
    _hist(e, now, "bot_consent_pressed", result=res, run_id=str(run_id)[:60] or None)
    return True


def record_bot_stop(ledger: Dict[str, Any], aid: str, reason: str, now: datetime, *, run_id: str = "") -> bool:
    """同意の更新が止まった: その口座の自動を止める（人が --set-mode で戻すまで動かない）。理由は短い語だけ。"""
    e = ledger["accounts"].get(aid)
    if not isinstance(e, dict):
        return False
    word = reason if re.match(r"^[a-z][a-z0-9_]{0,39}$", str(reason or "")) else "other"
    cur = e.get("renew_mode") or "human"
    e.update({"renew_mode": "stopped", "stopped_reason": word, "stopped_at": _stamp(now)})
    _hist(e, now, "bot_stopped", reason=word, frm=cur, run_id=str(run_id)[:60] or None)
    return True


# ---------------------------------------------------------------- 本人が更新したと伝えた時

def mark_owner(ledger: Dict[str, Any], aid: str, when: Optional[date], now: datetime) -> bool:
    e = ledger["accounts"].get(aid)
    if not isinstance(e, dict):
        return False
    d = when or now.astimezone(JST).date()
    e.update({
        "granted_at": _iso_day(d), "granted_by": "owner", "granted_basis": "owner",
        "expires_at": None, "expires_basis": "unknown", "broken_since": None,
        "broken_notified_for": None, "notified_for": None,
    })
    if e.get("rolling"):
        e["last_ok_at"] = _stamp(datetime(d.year, d.month, d.day, tzinfo=JST))
    _hist(e, now, "owner_marked")
    return True


def set_mode(ledger: Dict[str, Any], aid: str, mode: str, now: datetime) -> Tuple[bool, str]:
    e = ledger["accounts"].get(aid)
    if not isinstance(e, dict):
        return False, "no_account"
    cur = e.get("renew_mode") or "human"
    if mode not in MODES:
        return False, "bad_mode"
    if mode == cur:
        return True, "same"
    if mode not in MODE_NEXT.get(cur, ()):
        return False, f"not_allowed:{cur}->{mode}"
    e["renew_mode"] = mode
    if mode == "armed_once":
        e["armed_used"] = None  # 人が改めて「1回だけ本番」にした時だけ、使った印を外す
    _hist(e, now, "mode", frm=cur, to=mode)
    return True, "ok"


# ---------------------------------------------------------------- Todoist（手動の銀行の14日前）


def needs_notice(e: Dict[str, Any], now: datetime) -> Optional[Dict[str, Any]]:
    """期限が14日以内で、まだ知らせていない手動の銀行。延長型・自動にしている口座・期限が分からない口座は対象外。"""
    if e.get("rolling") or (e.get("renew_mode") or "human") != "human" or e.get("broken_since"):
        return None
    x = expiry(e, now)
    if not x["expires_at"] or x["days_left"] is None or x["days_left"] > NOTICE_DAYS:
        return None
    if e.get("notified_for") == x["expires_at"]:
        return None
    return x


def todoist_python() -> str:
    try:
        import jarvis_zaim_bank_notify as bn

        return bn.task_python()
    except Exception:
        return sys.executable


def build_task(acc: Dict[str, Any], e: Dict[str, Any], x: Dict[str, Any], cfg: Dict[str, Any], now: datetime) -> Dict[str, str]:
    name = display_name(acc, e)
    exp = _day(x["expires_at"])
    assert exp is not None
    due = max(exp - timedelta(days=TODO_LEAD_DAYS), now.astimezone(JST).date())
    md = f"{exp.month}/{exp.day}"
    basis = BASIS_LABEL.get(x["basis"], "未確認")
    left = x["days_left"]
    when = f"あと{left}日" if left is not None and left >= 0 else f"{-left}日過ぎ"
    lines = [
        f"{name} の連携の同意が {md} までです（{when}）。期限の根拠: {basis}。",
        "銀行のサイトで同意を更新してください（Zaim の「連携データを更新」を押すだけでは延びません）。",
    ]
    if x["basis"] == "estimated":
        lines.append("※ この期限は、最終同意日から90日とした仮の値です。銀行側の画面で実際の期限を確かめてください。")
    hints = _safe_hints(e.get("hints"))
    if hints:
        lines.append("手がかり: " + " / ".join(hints))
    lines.append("更新したらこのタスクに「更新した」とコメントしてください（閉じるのは確認のあと）。")
    todo = cfg.get("todoist_notify") or {}
    return {
        "lane": str(todo.get("lane") or "ai_raimo"),
        "label": str(todo.get("label") or "要Jarvis連携,quick"),
        "title": f"[Zaim] 同意の更新 {name} {md}まで",
        "note": "\n".join(lines),
        "due": due.isoformat(),
    }


def create_cmd(t: Dict[str, str]) -> List[str]:
    return [
        todoist_python(), str(REPO / "scripts" / "jarvis_todoist_api.py"), "create-task",
        "--lane", t["lane"], "--title", t["title"][:200], "--note", t["note"][:1500],
        "--label", t["label"], "--status", "オーナー確認", "--due", t["due"], "--json",
    ]


def comment_cmd(task_id: str, text: str) -> List[str]:
    return [todoist_python(), str(REPO / "scripts" / "jarvis_todoist_api.py"), "comment", "--task-id", str(task_id), "--text", text]


Runner = Callable[[List[str]], "subprocess.CompletedProcess[str]"]


def _run(cmd: List[str]) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True)


def notify(
    ledger: Dict[str, Any], cfg: Dict[str, Any], now: datetime, *, dry_run: bool = False, runner: Runner = _run
) -> List[Dict[str, Any]]:
    """Todoist の起票とコメント（閉じない・重複起票しない）。起票できた時だけ記録する。できなければ次の回にやり直す。"""
    out: List[Dict[str, Any]] = []
    for acc in link_targets(cfg):
        aid = str(acc["id"])
        e = ledger["accounts"].get(aid)
        if not isinstance(e, dict):
            continue
        # 復旧したら、起票済みのタスクにコメントだけ（閉じない）
        if e.get("todoist_task_id") and e.get("granted_at") and e.get("recovered_comment_for") != e.get("granted_at") \
                and e.get("notified_cycle") != e.get("granted_at") and not e.get("broken_since"):
            g = _day(e.get("granted_at"))
            text = f"同意の更新を確認しました。最終更新 {g.month}/{g.day}。" if g else "同意の更新を確認しました。"
            if dry_run:
                out.append({"id": aid, "action": "comment", "cmd": comment_cmd(str(e["todoist_task_id"]), text)[2:]})
            else:
                p = runner(comment_cmd(str(e["todoist_task_id"]), text))
                if p.returncode == 0:
                    e["recovered_comment_for"] = e.get("granted_at")
                    _hist(e, now, "todoist_comment")
                    out.append({"id": aid, "action": "commented", "task": str(e["todoist_task_id"])})
                else:
                    out.append({"id": aid, "action": "comment_failed", "rc": p.returncode})
        x = needs_notice(e, now)
        if not x:
            continue
        cycle = e.get("granted_at") or ""
        if e.get("todoist_task_id") and e.get("notified_cycle") == cycle:
            # 同じ同意の期間で期限の見込みだけが変わった: 新しく起票せず、既存のタスクにコメント
            exp = _day(x["expires_at"])
            text = f"期限の見込みが変わりました: {exp.month}/{exp.day}（根拠: {BASIS_LABEL.get(x['basis'], '未確認')}）。"
            if dry_run:
                out.append({"id": aid, "action": "comment", "cmd": comment_cmd(str(e["todoist_task_id"]), text)[2:]})
                continue
            p = runner(comment_cmd(str(e["todoist_task_id"]), text))
            if p.returncode == 0:
                e["notified_for"] = x["expires_at"]
                _hist(e, now, "todoist_comment")
                out.append({"id": aid, "action": "commented", "task": str(e["todoist_task_id"])})
            else:
                out.append({"id": aid, "action": "comment_failed", "rc": p.returncode})
            continue
        t = build_task(acc, e, x, cfg, now)
        if dry_run:
            out.append({"id": aid, "action": "create", "title": t["title"], "due": t["due"], "cmd": create_cmd(t)[2:]})
            continue
        p = runner(create_cmd(t))
        task_id = None
        if p.returncode == 0:
            try:
                task_id = json.loads((p.stdout or "").strip().splitlines()[-1]).get("id")
            except (ValueError, IndexError, AttributeError):
                task_id = None
        if p.returncode != 0 or not task_id:
            out.append({"id": aid, "action": "create_failed", "rc": p.returncode})
            continue
        e.update({"notified_for": x["expires_at"], "notified_cycle": cycle, "todoist_task_id": str(task_id)})
        _hist(e, now, "todoist_created", due=t["due"])
        out.append({"id": aid, "action": "created", "task": str(task_id)})
    return out


# ---------------------------------------------------------------- 朝のまとめの行


def morning_lines(ledger: Dict[str, Any], cfg: Dict[str, Any], now: datetime) -> List[Tuple[str, str, str]]:
    """朝のまとめに出す行: (口座 id, 重複よけの印, 本文)。同じ印は一度だけ。"""
    today = now.astimezone(JST).date()
    out: List[Tuple[str, str, str]] = []
    for acc in link_targets(cfg):
        aid = str(acc["id"])
        e = ledger["accounts"].get(aid)
        if not isinstance(e, dict) or e.get("broken_since") or acc.get("_private_hold"):
            continue  # 同意し直し待ちの印がある口座は、本人が分かっているので朝の行に出さない
        name = display_name(acc, e)
        reported = set(e.get("morning_reported") or [])
        x = expiry(e, now)
        g = _day(e.get("granted_at"))
        if e.get("granted_by") == "bot" and g and (today - g).days <= 1:
            key = f"renewed:{g.isoformat()}"
            if key not in reported:
                nxt = _day(x["expires_at"])
                tail = f"。次の期限 {nxt.month}/{nxt.day}（{BASIS_LABEL.get(x['basis'], '未確認')}）" if nxt else ""
                out.append((aid, key, f"{name}：同意を更新しました（{g.month}/{g.day}）{tail}"))
        exp = _day(x["expires_at"])
        left = x["days_left"]
        if not exp or left is None:
            continue
        if e.get("rolling") and left <= ROLLING_WARN_DAYS:
            key = f"rolling:{exp.isoformat()}"
            if key not in reported:
                basis = BASIS_LABEL.get(x["basis"], "未確認")
                what = (f"更新が通らないと{exp.month}/{exp.day}に切れます（あと{left}日・{basis}）" if left >= 0
                        else f"同意の期限（{exp.month}/{exp.day}・{basis}）を過ぎています。更新が通っていません")
                out.append((aid, key, f"{name}：{what}"))
        elif not e.get("rolling") and left <= NOTICE_DAYS and (e.get("renew_mode") or "human") != "auto":
            key = f"due:{exp.isoformat()}"
            if key not in reported:
                out.append((aid, key, f"{name}：同意の期限 {exp.month}/{exp.day}（あと{left}日・{BASIS_LABEL.get(x['basis'], '未確認')}）。Todoistに起票済み"
                            if e.get("notified_for") == x["expires_at"] else
                            f"{name}：同意の期限 {exp.month}/{exp.day}（あと{left}日・{BASIS_LABEL.get(x['basis'], '未確認')}）"))
    return out


def mark_reported(ledger: Dict[str, Any], items: List[Tuple[str, str, str]]) -> None:
    for aid, key, _text in items:
        e = ledger["accounts"].get(aid)
        if isinstance(e, dict):
            e["morning_reported"] = (e.get("morning_reported") or [])[-(REPORTED_KEEP - 1):] + [key]


def morning_payload(items: List[Tuple[str, str, str]]) -> Dict[str, Any]:
    head = f"【613 Zaim同意】{len(items)}件"
    body = "\n".join(f"・{t}" for _a, _k, t in items[:6])
    more = f"\n（ほか{len(items) - 6}件）" if len(items) > 6 else ""
    return {"text": head, "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": f"{head}\n\n{body}{more}"}}],
            "username": "613 財務ログイン"}


def post_morning(
    ledger: Dict[str, Any], cfg: Dict[str, Any], now: datetime, poster: Callable[[Dict[str, Any]], bool]
) -> int:
    """朝(7時以降の最初の周)に1回。Slack に届いたと確かめられた時だけ「出した」と記録する。"""
    now = now.astimezone(JST)
    if now.hour < 7 or now.hour >= 22:
        return 0
    day = now.strftime("%Y-%m-%d")
    if day in (ledger.get("reported_days") or []):
        return 0
    items = morning_lines(ledger, cfg, now)
    if not items:
        return 0
    if not poster(morning_payload(items)):
        return 0
    mark_reported(ledger, items)
    ledger["reported_days"] = (ledger.get("reported_days") or [])[-6:] + [day]
    return len(items)


def post_breaks(
    ledger: Dict[str, Any], cfg: Dict[str, Any], now: datetime, poster: Callable[[Dict[str, Any]], bool]
) -> int:
    """切れて止まった時はすぐ知らせる（夜は出さない）。同じ止まりでは1回だけ。同意し直し待ちの印がある口座は出さない。"""
    now = now.astimezone(JST)
    if now.hour < 7 or now.hour >= 22:
        return 0
    n = 0
    for acc in link_targets(cfg):
        e = ledger["accounts"].get(str(acc["id"]))
        if not isinstance(e, dict) or not e.get("broken_since") or acc.get("_private_hold"):
            continue
        if e.get("broken_notified_for") == e["broken_since"]:
            continue
        name = display_name(acc, e)
        text = f"【613 Zaim同意】{name}：連携が切れています（同意の更新が必要）"
        if poster({"text": text, "username": "613 財務ログイン"}):
            e["broken_notified_for"] = e["broken_since"]
            _hist(e, now, "broken_notified")
            n += 1
    return n


# ---------------------------------------------------------------- CLI


def _load_cfg() -> Dict[str, Any]:
    import jarvis_zaim_bank_sync_check as bsc

    return bsc.load_cfg()


def _now() -> datetime:
    return datetime.now(JST)


def status_rows(ledger: Dict[str, Any], cfg: Dict[str, Any], now: datetime) -> List[Dict[str, Any]]:
    rows = []
    for acc in link_targets(cfg):
        aid = str(acc["id"])
        e = ledger["accounts"].get(aid)
        if not isinstance(e, dict):
            rows.append({"id": aid, "state": "not_in_ledger"})
            continue
        x = expiry(e, now)
        rows.append({
            "id": aid, "expires_at": x["expires_at"], "days_left": x["days_left"], "basis": x["basis"],
            "rolling": x["rolling"], "renew_mode": x["renew_mode"], "granted_at": e.get("granted_at"),
            "granted_by": e.get("granted_by"), "broken": bool(e.get("broken_since")),
            "todoist": bool(e.get("todoist_task_id")),
            # ボットが同意を押した時刻（確かめが済むまでは「押しただけ」）と、止まった時の理由の語
            "bot_consent_at": e.get("bot_consent_at"), "bot_confirmed": bool(e.get("bot_confirmed_at")),
            "stopped_reason": e.get("stopped_reason") if x["renew_mode"] == "stopped" else None,
        })
    return rows


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--seed", action="store_true", help="--update と一緒に、seed の初期値を入れる")
    ap.add_argument("--notify", action="store_true")
    ap.add_argument("--morning-lines", action="store_true")
    ap.add_argument("--post", action="store_true", help="--morning-lines の行を Slack へ出す（届いた時だけ記録）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--mark-owner", metavar="ID")
    ap.add_argument("--date", default="")
    ap.add_argument("--set-mode", nargs=2, metavar=("ID", "MODE"))
    args = ap.parse_args(argv)
    now = _now()
    try:
        cfg = _load_cfg()
        ledger = load_ledger()
    except LedgerError as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2
    changed = False
    out: Dict[str, Any] = {"ok": True}
    rc = 0
    try:
        if args.mark_owner:
            when = _day(args.date) if args.date else None
            out["mark_owner"] = mark_owner(ledger, args.mark_owner, when, now)
            changed = changed or bool(out["mark_owner"])
        if args.set_mode:
            ok, why = set_mode(ledger, args.set_mode[0], args.set_mode[1], now)
            out["set_mode"] = {"ok": ok, "why": why}
            changed = changed or (ok and why == "ok")
        if args.update:
            if args.seed:
                out["seeded"] = apply_seed(ledger, load_seed(), cfg, now)
            snap = zonline.load_snapshot()
            ok, why = zonline.snapshot_usable(snap, max_age_days=float((cfg.get("online_status") or {}).get("snapshot_max_age_days") or 5), now=now)
            if ok:
                out["events"] = observe(ledger, snap, cfg, linklog.load(days=120, now=now), now)
            else:
                out["snapshot"] = why  # 写しが無い・古い時は台帳を動かさない
            changed = True
            if not args.dry_run:
                from jarvis_relogin_requests import slack_poster
                out["broken_posted"] = post_breaks(ledger, cfg, now, slack_poster)
        if args.notify:
            res = notify(ledger, cfg, now, dry_run=args.dry_run)
            out["notify"] = res
            changed = changed or not args.dry_run
            if any(r.get("action", "").endswith("_failed") for r in res):
                rc = 3
        if args.morning_lines:
            items = morning_lines(ledger, cfg, now)
            out["morning"] = [{"id": a, "key": k, "text": t} for a, k, t in items]
            if args.post and not args.dry_run:
                from jarvis_relogin_requests import slack_poster
                out["morning_posted"] = post_morning(ledger, cfg, now, slack_poster)
                changed = True
        if args.status or not any((args.update, args.notify, args.morning_lines, args.mark_owner, args.set_mode)):
            out["status"] = status_rows(ledger, cfg, now)
        if changed and not args.dry_run:
            save_ledger(ledger, now=now)
    except LedgerError as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
