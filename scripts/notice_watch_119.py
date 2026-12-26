#!/usr/bin/env python3
"""119 お知らせ見張り係：AI を使わない「ふるい」（アイテム510・2026-12-13）。

admin の Gmail 受信を読むだけ（送信・既読化・ラベル・削除はしない）。
Orca の自動実行の precheck として 5 分おきに回し、当たった時だけ AI（Sonnet）が起きる。

  python3 scripts/notice_watch_119.py --precheck   # 当たりあり/失敗通知 exit 0・無し exit 1
  python3 scripts/notice_watch_119.py --show       # pending/failure を JSON で出す
  python3 scripts/notice_watch_119.py --ack ID...  # 知らせ終えた物を notified へ
  python3 scripts/notice_watch_119.py --ack-failure
  python3 scripts/notice_watch_119.py --stats [--days 7]

Gmail の読み方（新しい OAuth・token は作らない）:
  jarvis_night_triage_general.MANUAL_DIR の gmail_to_yoritoori.build_service_for_token を
  admin の token（token_livingsupport.json／GMAIL_ADMIN_TOKEN_PATH）と gmail.readonly だけで使う。

環境変数: NOTICE_WATCH_STATE_DIR（状態フォルダ）／NOTICE_WATCH_KEYWORDS（語の一覧 YAML）／
          GMAIL_ADMIN_TOKEN_PATH（admin token）。秘密の値は出力しない。
"""
from __future__ import annotations

import argparse
import base64
import html
import json
import os
import re
import sys
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
KEYWORDS_DEFAULT = (
    REPO / "docs/AIエージェントチーム/100_連絡・物件動向把握室/119_お知らせ見張り係/config/keywords.yaml"
)
MANUAL_DIR = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
FAILURE_REPEAT_HOURS = 6  # 同じ失敗が続く間、最初の1回の後は6時間に1回だけ起こす
OVERLAP_SECONDS = 300  # 取りこぼし防止の重なり（既知IDで重複は弾く）
MAX_MESSAGES = 200
DEADLINE_SECONDS = 50  # 60 秒以内に終える
NOTIFIED_KEEP_DAYS = 90


# ---------------------------------------------------------------- 設定・状態

def state_dir() -> Path:
    p = os.environ.get("NOTICE_WATCH_STATE_DIR") or "~/.jarvis_state/notice_watch_119"
    return Path(p).expanduser()


def norm(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").lower()


def load_keywords(path: Optional[Path] = None) -> Dict[str, Any]:
    import yaml

    p = path or Path(os.environ.get("NOTICE_WATCH_KEYWORDS") or KEYWORDS_DEFAULT)
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def _read_json(p: Path, default: Any) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except Exception:
        return default


def _write_json(p: Path, data: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(p))


def _iso(dt: datetime) -> str:
    return dt.astimezone(JST).isoformat(timespec="seconds")


def _parse_iso(s: Any) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(str(s))
        return dt if dt.tzinfo else dt.replace(tzinfo=JST)
    except Exception:
        return None


# ---------------------------------------------------------------- 判定（語の照合だけ）

_DATE_PATTERNS = [
    # 2026年12月17日 / 12月17日
    re.compile(r"(?<![\d/])(?:(\d{4})年\s*)?(\d{1,2})月\s*(\d{1,2})日"),
    # 2026/12/17
    re.compile(r"(?<![\d/])(\d{4})/(\d{1,2})/(\d{1,2})(?![\d/])"),
    # 12/17
    re.compile(r"(?<![\d/.])()(\d{1,2})/(\d{1,2})(?![\d/])"),
]


def extract_dates(text: str, today: date) -> List[date]:
    """本文から素直な形の日付を取り出す（年なしは今年。過去すぎれば翌年）。"""
    t = norm(text)
    out: List[date] = []
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(t):
            y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
            try:
                if y:
                    dt = date(int(y), mo, d)
                else:
                    dt = date(today.year, mo, d)
                    if dt < today - timedelta(days=30):
                        dt = date(today.year + 1, mo, d)
            except ValueError:
                continue
            out.append(dt)
    return out


def extract_due(text: str, today: date) -> Optional[date]:
    """今日以降でいちばん近い日付。取れなければ None。"""
    future = sorted(d for d in extract_dates(text, today) if d >= today)
    return future[0] if future else None


def _hits(words: List[str], text_n: str) -> List[str]:
    return [w for w in words if norm(w) in text_n]


def classify(
    subject: str, sender: str, body: str, kw: Dict[str, Any], today: date
) -> Optional[Dict[str, Any]]:
    """当たらなければ None。当たれば {kinds, words, urgent, urgent_reasons, due}。"""
    body_chars = int(kw.get("body_chars") or 2000)
    text = "\n".join([subject or "", sender or "", (body or "")[:body_chars]])
    text_n = norm(text)

    kinds: List[str] = []
    words: List[str] = []
    for kid, spec in (kw.get("kinds") or {}).items():
        h = _hits(list(spec.get("words") or []), text_n)
        if h:
            kinds.append(kid)
            words.extend(h)
    if not kinds:
        return None

    ex = kw.get("exclude") or {}
    if _hits(list(ex.get("promo_words") or []), text_n) and not _hits(
        list(ex.get("unless_words") or []), text_n
    ):
        return None

    urg = kw.get("urgent") or {}
    reasons: List[str] = []
    uw = _hits(list(urg.get("words") or []), text_n)
    if uw:
        reasons.append("強い語")
    due = extract_due(text, today)
    within = int(urg.get("due_within_days") or 3)
    if due is not None and (due - today).days <= within:
        reasons.append("期日が近い")
    return {
        "kinds": kinds,
        "words": sorted(set(words)),
        "urgent": bool(reasons),
        "urgent_reasons": reasons,
        "due": due.isoformat() if due else None,
    }


# ---------------------------------------------------------------- 状態の更新

def add_hits(
    sdir: Path, messages: List[Dict[str, Any]], kw: Dict[str, Any], now: datetime
) -> int:
    """messages を判定し、当たりを pending に足す。notified/pending にある ID は足さない。"""
    pending = _read_json(sdir / "pending.json", {"items": []})
    notified = _read_json(sdir / "notified.json", {"ids": {}})
    known = {i["id"] for i in pending["items"]} | set(notified["ids"])
    added = 0
    for m in messages:
        mid = m["id"]
        if mid in known:
            continue
        r = classify(m.get("subject", ""), m.get("from", ""), m.get("body", ""), kw, now.date())
        if r is None:
            continue
        item = {
            "id": mid,
            "found_at": _iso(now),
            "received_at": m.get("received_at"),
            "subject": m.get("subject", ""),
            "from": m.get("from", ""),
            "snippet": (m.get("body", "") or "")[:300],
        }
        item.update(r)
        pending["items"].append(item)
        known.add(mid)
        added += 1
        sdir.mkdir(parents=True, exist_ok=True)
        with (sdir / "hits.jsonl").open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {"ts": _iso(now), "id": mid, "kinds": r["kinds"], "urgent": r["urgent"], "due": r["due"]},
                    ensure_ascii=False,
                )
                + "\n"
            )
    if added:
        _write_json(sdir / "pending.json", pending)
    return added


def handle_failure(sdir: Path, reason: str, now: datetime) -> bool:
    """失敗を記録。AI を起こす（exit 0）なら True。最初の1回と、その後は6時間に1回だけ。"""
    p = sdir / "failure.json"
    cur = _read_json(p, None)
    if not cur or cur.get("recovered_at"):
        _write_json(
            p,
            {
                "reason": reason,
                "first_at": _iso(now),
                "last_at": _iso(now),
                "last_alert_at": _iso(now),
                "count": 1,
            },
        )
        return True
    cur["reason"] = reason
    cur["last_at"] = _iso(now)
    cur["count"] = int(cur.get("count", 0)) + 1
    last = _parse_iso(cur.get("last_alert_at"))
    alert = last is None or now - last >= timedelta(hours=FAILURE_REPEAT_HOURS)
    if alert:
        cur["last_alert_at"] = _iso(now)
    _write_json(p, cur)
    return alert


def run_precheck(
    sdir: Path,
    fetch: Callable[[int], List[Dict[str, Any]]],
    kw: Dict[str, Any],
    now: datetime,
) -> int:
    """fetch(after_ms) は新しい順でなくてよい。戻り値は exit code。"""
    state = _read_json(sdir / "state.json", {})
    first_h = int(kw.get("first_run_hours") or 24)
    after_ms = int(state.get("last_seen_ms") or (now - timedelta(hours=first_h)).timestamp() * 1000)
    try:
        messages = fetch(after_ms)
    except Exception as e:  # noqa: BLE001 理由は種類だけ（秘密を出さない）
        handle = handle_failure(sdir, describe_error(e), now)
        return 0 if handle else 1
    cur = _read_json(sdir / "failure.json", None)
    if cur and not cur.get("recovered_at"):
        cur["recovered_at"] = _iso(now)
        _write_json(sdir / "failure.json", cur)
    messages = [m for m in messages if int(m.get("internal_ms", 0)) > after_ms]
    add_hits(sdir, messages, kw, now)
    # 全件見終えた時だけ、実行時刻から少し戻した所まで進める
    truncated = any(m.get("_truncated") for m in messages)
    if truncated and messages:
        new_seen = max(int(m["internal_ms"]) for m in messages)
    else:
        new_seen = int(now.timestamp() * 1000) - OVERLAP_SECONDS * 1000
    state["last_seen_ms"] = max(new_seen, after_ms)
    state["last_run_at"] = _iso(now)
    _write_json(sdir / "state.json", state)
    pending = _read_json(sdir / "pending.json", {"items": []})
    return 0 if pending["items"] else 1


def describe_error(e: BaseException) -> str:
    """失敗の理由を短く（値は出さない）。"""
    name = type(e).__name__
    status = getattr(getattr(e, "resp", None), "status", None)
    low = (str(e) or "").lower()
    if "invalid_grant" in low or name == "RefreshError":
        kind = "token切れ(invalid_grant)"
    elif status:
        kind = "Gmail API 応答 %s" % status
    elif any(k in name for k in ("Timeout", "Connection", "Socket", "URLError", "gaierror", "Transport")) or isinstance(
        e, OSError
    ):
        kind = "ネット不通・タイムアウト"
    elif isinstance(e, RuntimeError) and "token missing" in low:
        kind = "tokenファイルなし"
    else:
        kind = "その他"
    return "%s（%s）" % (kind, name)


def do_ack(sdir: Path, ids: List[str], now: datetime) -> Dict[str, Any]:
    pending = _read_json(sdir / "pending.json", {"items": []})
    notified = _read_json(sdir / "notified.json", {"ids": {}})
    want = set(ids)
    keep, moved = [], []
    for it in pending["items"]:
        (moved if it["id"] in want else keep).append(it)
    for it in moved:
        notified["ids"][it["id"]] = _iso(now)
    cutoff = now - timedelta(days=NOTIFIED_KEEP_DAYS)
    notified["ids"] = {
        k: v for k, v in notified["ids"].items() if (_parse_iso(v) or now) >= cutoff
    }
    pending["items"] = keep
    _write_json(sdir / "pending.json", pending)
    _write_json(sdir / "notified.json", notified)
    return {
        "acked": [i["id"] for i in moved],
        "not_found": sorted(want - {i["id"] for i in moved}),
        "pending_left": len(keep),
    }


def do_stats(sdir: Path, days: int, now: datetime) -> Dict[str, Any]:
    cutoff = now - timedelta(days=days)
    total = urgent = 0
    by_kind: Dict[str, int] = {}
    p = sdir / "hits.jsonl"
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                h = json.loads(line)
            except Exception:
                continue
            ts = _parse_iso(h.get("ts"))
            if ts is None or ts < cutoff:
                continue
            total += 1
            urgent += 1 if h.get("urgent") else 0
            for k in h.get("kinds", []):
                by_kind[k] = by_kind.get(k, 0) + 1
    return {"days": days, "total": total, "urgent": urgent, "by_kind": by_kind}


# ---------------------------------------------------------------- Gmail（読むだけ）

def _header_map(payload: Dict[str, Any]) -> Dict[str, str]:
    return {(h.get("name") or "").lower(): h.get("value") or "" for h in payload.get("headers") or []}


def _body_text(payload: Dict[str, Any], limit: int) -> str:
    def dec(data: str) -> str:
        try:
            return base64.urlsafe_b64decode(data.encode("utf-8")).decode("utf-8", errors="replace")
        except Exception:
            return ""

    def walk(part: Dict[str, Any], want: str) -> str:
        mime = (part.get("mimeType") or "").lower()
        data = (part.get("body") or {}).get("data")
        if data and mime.startswith(want):
            return dec(data)
        return "\n".join(t for t in (walk(p, want) for p in part.get("parts") or []) if t)

    txt = walk(payload, "text/plain")
    if not txt:
        raw = walk(payload, "text/html")
        txt = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return re.sub(r"\s+", " ", txt).strip()[:limit]


def gmail_fetch(after_ms: int, body_chars: int = 2000, deadline: Optional[float] = None) -> List[Dict[str, Any]]:
    """admin の受信から after_ms より後のメールを取る（読み取りだけ）。"""
    import socket

    socket.setdefaulttimeout(20)
    sys.path.insert(0, str(MANUAL_DIR))
    from gmail_to_yoritoori import build_service_for_token  # type: ignore
    from gmail_api_scopes import GMAIL_SCOPES_READONLY  # type: ignore

    tok = (os.environ.get("GMAIL_ADMIN_TOKEN_PATH") or "").strip()
    token = Path(tok) if tok else MANUAL_DIR / "token_livingsupport.json"
    if not token.is_file():
        raise RuntimeError("admin token missing")
    service, _ = build_service_for_token(token, scopes=list(GMAIL_SCOPES_READONLY), open_browser=False)
    if not service:
        raise RuntimeError("failed to build Gmail service for admin")
    after_s = max(0, after_ms // 1000 - 60)
    q = "in:inbox after:%d" % after_s
    ids: List[str] = []
    token_p = None
    while len(ids) < MAX_MESSAGES:
        kw: Dict[str, Any] = {"userId": "me", "q": q, "maxResults": 100}
        if token_p:
            kw["pageToken"] = token_p
        r = service.users().messages().list(**kw).execute()
        ids.extend(m["id"] for m in r.get("messages") or [])
        token_p = r.get("nextPageToken")
        if not token_p:
            break
    out: List[Dict[str, Any]] = []
    for mid in ids[:MAX_MESSAGES]:
        if deadline and time.time() > deadline:
            for o in out:
                o["_truncated"] = True
            break
        m = service.users().messages().get(userId="me", id=mid, format="full").execute()
        ms = int(m.get("internalDate") or 0)
        if ms <= after_ms:
            continue
        h = _header_map(m.get("payload") or {})
        out.append(
            {
                "id": mid,
                "internal_ms": ms,
                "received_at": _iso(datetime.fromtimestamp(ms / 1000.0, tz=JST)),
                "subject": h.get("subject", ""),
                "from": h.get("from", ""),
                "body": _body_text(m.get("payload") or {}, body_chars),
            }
        )
    out.sort(key=lambda x: x["internal_ms"])
    return out


# ---------------------------------------------------------------- CLI

def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="119 お知らせ見張り係のふるい（AI なし・読むだけ）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--precheck", action="store_true")
    g.add_argument("--show", action="store_true")
    g.add_argument("--ack", nargs="+", metavar="ID")
    g.add_argument("--ack-failure", action="store_true")
    g.add_argument("--stats", action="store_true")
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args(argv)
    sdir = state_dir()
    now = datetime.now(JST)

    if a.show:
        print(
            json.dumps(
                {
                    "pending": _read_json(sdir / "pending.json", {"items": []})["items"],
                    "failure": _read_json(sdir / "failure.json", None),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if a.ack:
        print(json.dumps(do_ack(sdir, a.ack, now), ensure_ascii=False))
        return 0
    if a.ack_failure:
        p = sdir / "failure.json"
        existed = p.is_file()
        if existed:
            p.unlink()
        print(json.dumps({"cleared": existed}))
        return 0
    if a.stats:
        print(json.dumps(do_stats(sdir, a.days, now), ensure_ascii=False))
        return 0

    kw = load_keywords()
    deadline = time.time() + DEADLINE_SECONDS
    code = run_precheck(
        sdir,
        lambda after_ms: gmail_fetch(after_ms, int(kw.get("body_chars") or 2000), deadline),
        kw,
        now,
    )
    pend = len(_read_json(sdir / "pending.json", {"items": []})["items"])
    fail = bool(_read_json(sdir / "failure.json", None))
    print("pending=%d failure=%s exit=%d" % (pend, "yes" if fail else "no", code))
    return code


if __name__ == "__main__":
    sys.exit(main())
