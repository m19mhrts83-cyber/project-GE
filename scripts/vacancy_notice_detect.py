#!/usr/bin/env python3
"""空室の始まり（管理会社からの解約通知）をメールで見つける。AI は使わない。読むだけ。

515 のフロー「空室 → 募集図面」の工程1。estate／m19m の受信は admin に転送されているので、
admin の Gmail を読む（送信・既読化・ラベル・削除はしない）。

  python3 scripts/vacancy_notice_detect.py --dry-run --since 2026-01-01   # 過去メールで試す（状態を書かない）
  python3 scripts/vacancy_notice_detect.py --precheck                      # 定時用: 新しい当たりあり exit 0／無し exit 1
  python3 scripts/vacancy_notice_detect.py --show                          # 未処理の当たり（pending）を出す
  python3 scripts/vacancy_notice_detect.py --ack ID...                     # 工程2へ渡し終えた物を外す

設定（公開リポに置かない）: 環境変数 VACANCY_NOTICE_CONFIG（json）。管理会社の送り主・物件名・自分の送り主。
  例は docs の 515 フォルダ `空室募集図面_フロー_20261219.md`。
状態: VACANCY_NOTICE_STATE_DIR（既定 ~/.jarvis_state/vacancy_notice）。
Gmail の読み方は 119（notice_watch_119.py）と同じ: admin の token と gmail.readonly だけ。

出力には本文を載せない（契約者名などが入るため）。件名・送り主のドメイン・当たった語・物件・号室だけ。
設定が読めない・Gmail が読めない時は「当たりなし」にせず、失敗として exit 2。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

JST = timezone(timedelta(hours=9))
MAX_MESSAGES = 300

# 語の重み。強＝解約・退去の「予定」を知らせる語。後＝退去後の精算など（空室は始まっている）
STRONG = ["解約通知", "解約届", "解約予告", "解約のお知らせ", "解約のご連絡", "解約申込", "解約の申し出", "解約申請",
          "退去予定", "退去のお知らせ", "退去のご連絡", "退去届", "退去日", "解約日", "明渡し", "明け渡し", "退去連絡"]
WEAK = ["解約", "退去", "退室", "転居"]
AFTER = ["解約精算", "敷金精算", "退去立会", "退去立ち会い", "原状回復"]
# 空室の始まりではない（募集の続き・入居が決まった・自分の送信など）
NOT_START = ["入居申込", "入居決定", "募集", "申込のご報告", "契約更新", "更新のご案内"]
# 返信の引用はここから先を読まない（引用の中の語で当てない）
QUOTE_MARKERS = ["-----original message-----", "----- original message -----", "-----original", "差出人:", "送信元:",
                 "from:", "wrote:", "のメッセージ:"]
REPEAT_DAYS = 60  # 同じ物件・号室は 60 日の間は1件にまとめる


def strip_quote(body: str) -> str:
    b = norm(body)
    cut = min([i for i in (b.find(m) for m in QUOTE_MARKERS) if i > 0] or [len(body)])
    return body[:cut]


def norm(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").lower()


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    p = path or os.environ.get("VACANCY_NOTICE_CONFIG")
    if not p:
        raise RuntimeError("設定が無い（VACANCY_NOTICE_CONFIG か --config）")
    cfg = json.loads(Path(os.path.expanduser(p)).read_text(encoding="utf-8"))
    if not cfg.get("managers") or not cfg.get("properties"):
        raise RuntimeError("設定に managers／properties が無い")
    return cfg


def match_property(text: str, cfg: Dict[str, Any]) -> List[str]:
    """物件名を探す。長い別名から先に当て、当てた所は消す（「◯◯II」を「◯◯I」と取り違えない）。"""
    t = norm(text)
    pairs: List[Tuple[str, str]] = []
    for p in cfg.get("properties") or []:
        for a in [p["name"], *(p.get("aliases") or [])]:
            pairs.append((norm(a), p["name"]))
    pairs.sort(key=lambda x: -len(x[0]))
    found: List[str] = []
    for alias, name in pairs:
        if alias and alias in t:
            t = t.replace(alias, " ")
            if name not in found:
                found.append(name)
    return found


def match_rooms(text: str) -> List[str]:
    t = norm(text)
    rooms = re.findall(r"(\d{3,4})\s*号室", t)
    rooms += re.findall(r"部屋番号\s*[:：]?\s*(\d{3,4})", t)
    rooms += re.findall(r"(?:Ⅰ|ⅱ|ii|i|通)\s*(\d{3})(?!\d)", t)
    out: List[str] = []
    for r in rooms:
        if r not in out:
            out.append(r)
    return out


def sender_addr(from_header: str) -> str:
    m = re.search(r"<([^>]+)>", from_header or "")
    return norm(m.group(1) if m else (from_header or "")).strip()


def manager_of(addr: str, cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for m in cfg.get("managers") or []:
        for f in m.get("from") or []:
            f = norm(f)
            if addr == f or addr.endswith("@" + f) or addr.endswith("." + f):
                return m
    return None


def classify(msg: Dict[str, Any], cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """1通を判定する。当たりでなければ None。本文は判定に使うが結果には残さない。"""
    subj, body = msg.get("subject") or "", strip_quote(msg.get("body") or "")
    addr = sender_addr(msg.get("from") or "")
    if addr in {norm(s) for s in cfg.get("self_senders") or []}:
        return None
    mgr = manager_of(addr, cfg)
    if mgr is None:
        return None
    subj_n, all_n = norm(subj), norm(subj + " " + body)
    strong = [w for w in STRONG if norm(w) in all_n]
    after = [w for w in AFTER if norm(w) in all_n]
    weak = [w for w in WEAK if norm(w) in all_n and not any(norm(w) in norm(s) for s in strong + after)]
    not_start = [w for w in NOT_START if norm(w) in subj_n]
    if not (strong or after or weak):
        return None
    is_reply = subj_n.startswith(("re:", "re：", "fw:", "fwd:"))
    if strong and not not_start:
        kind, score = "解約通知", 3
    elif after and not not_start:
        kind, score = "退去後の精算（空室は始まっている）", 2
    elif weak and not not_start:
        kind, score = "解約・退去の話題（要確認）", 1
    else:
        kind, score = "空室の始まりではない（募集・入居の続き）", 0
    if is_reply and score > 0:
        score -= 1 if score > 1 else 0
        kind += "（返信のやり取り）"
    props = match_property(subj + " " + body, cfg) or list(mgr.get("properties") or [])
    rooms = match_rooms(subj + " " + body)
    return {
        "id": msg.get("id"),
        "received_at": msg.get("received_at"),
        "from_domain": addr.split("@")[-1],
        "manager": mgr.get("name"),
        "subject": subj[:120],
        "kind": kind,
        "score": score,
        "words": {"strong": strong, "after": after, "weak": weak, "not_start": not_start},
        "property": props,
        "room": rooms,
    }


# ---------------------------------------------------------------- Gmail（読むだけ）

def gmail_search(q: str, body_chars: int = 3000) -> List[Dict[str, Any]]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import notice_watch_119 as nw  # noqa: E402  119 と同じ読み方・同じ token

    sys.path.insert(0, str(nw.MANUAL_DIR))
    from gmail_to_yoritoori import build_service_for_token  # type: ignore
    from gmail_api_scopes import GMAIL_SCOPES_READONLY  # type: ignore

    tok = (os.environ.get("GMAIL_ADMIN_TOKEN_PATH") or "").strip()
    cands = [Path(tok)] if tok else [nw.MANUAL_DIR / "token_livingsupport.json",
                                     Path.home() / "git-repos" / nw.MANUAL_DIR.relative_to(nw.REPO) / "token_livingsupport.json"]
    token = next((c for c in cands if c.is_file()), None)  # 子ワークツリーには token が無いので Mac の本体も見る
    if token is None:
        raise RuntimeError("admin token が無い")
    service, _ = build_service_for_token(token, scopes=list(GMAIL_SCOPES_READONLY), open_browser=False)
    if not service:
        raise RuntimeError("Gmail に接続できない")
    ids: List[str] = []
    page = None
    while len(ids) < MAX_MESSAGES:
        kw: Dict[str, Any] = {"userId": "me", "q": q, "maxResults": 100}
        if page:
            kw["pageToken"] = page
        r = service.users().messages().list(**kw).execute()
        ids.extend(m["id"] for m in r.get("messages") or [])
        page = r.get("nextPageToken")
        if not page:
            break
    out = []
    for mid in ids[:MAX_MESSAGES]:
        m = service.users().messages().get(userId="me", id=mid, format="full").execute()
        h = nw._header_map(m.get("payload") or {})
        ms = int(m.get("internalDate") or 0)
        out.append({"id": mid, "internal_ms": ms,
                    "received_at": datetime.fromtimestamp(ms / 1000, tz=JST).isoformat(timespec="minutes"),
                    "subject": h.get("subject", ""), "from": h.get("from", ""),
                    "body": nw._body_text(m.get("payload") or {}, body_chars)})
    out.sort(key=lambda x: x["internal_ms"])
    return out


def build_query(cfg: Dict[str, Any], since: date, until: Optional[date] = None) -> str:
    froms = sorted({f for m in cfg["managers"] for f in m.get("from") or []})
    q = f"after:{since:%Y/%m/%d} " + "(" + " OR ".join(f"from:{f}" for f in froms) + ")"
    if until:
        q += f" before:{until:%Y/%m/%d}"
    return q + " -in:sent -in:drafts"


# ---------------------------------------------------------------- 状態

def state_dir() -> Path:
    return Path(os.environ.get("VACANCY_NOTICE_STATE_DIR") or "~/.jarvis_state/vacancy_notice").expanduser()


def _read(p: Path, default: Any) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def _write(p: Path, data: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def run(cfg: Dict[str, Any], since: date, until: Optional[date], min_score: int,
        fetch=gmail_search) -> Dict[str, Any]:
    q = build_query(cfg, since, until)
    msgs = fetch(q)
    hits = [h for h in (classify(m, cfg) for m in msgs) if h]
    good = [h for h in hits if h["score"] >= min_score]
    return {"query": q, "scanned": len(msgs), "hits": good, "below": [h for h in hits if h["score"] < min_score],
            "groups": group_hits(good)}


def hit_key(h: Dict[str, Any]) -> str:
    return "|".join([",".join(h.get("property") or ["?"]), ",".join(h.get("room") or ["?"])])


def group_hits(hits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """同じ物件・号室の当たりを、最初の1通にまとめる（工程2へ渡すのは最初の1通）。"""
    groups: Dict[str, Dict[str, Any]] = {}
    for h in sorted(hits, key=lambda x: x["received_at"]):
        k = hit_key(h)
        g = groups.get(k)
        if g and (datetime.fromisoformat(h["received_at"]) - datetime.fromisoformat(g["last_at"])).days <= REPEAT_DAYS:
            g["ids"].append(h["id"])
            g["last_at"] = h["received_at"]
            g["best_score"] = max(g["best_score"], h["score"])
            continue
        groups[k + "@" + h["received_at"]] = groups[k] = {
            "key": k, "property": h["property"], "room": h["room"], "first_at": h["received_at"],
            "last_at": h["received_at"], "first_id": h["id"], "first_kind": h["kind"],
            "first_subject": h["subject"], "best_score": h["score"], "ids": [h["id"]]}
    seen, out = set(), []
    for g in groups.values():
        if id(g) not in seen:
            seen.add(id(g))
            out.append(g)
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="解約通知メールの見張り（読むだけ・AI なし）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true", help="過去メールで試す。状態を書かない")
    g.add_argument("--precheck", action="store_true", help="定時用。新しい当たりを pending に足す")
    g.add_argument("--show", action="store_true")
    g.add_argument("--ack", nargs="+", metavar="ID")
    ap.add_argument("--since", help="YYYY-MM-DD（dry-run 既定 180 日前／precheck 既定は前回の続き）")
    ap.add_argument("--until", help="YYYY-MM-DD")
    ap.add_argument("--min-score", type=int, default=2, help="当たりにする点（3=解約通知 2=精算 1=話題）")
    ap.add_argument("--config")
    a = ap.parse_args(argv)
    sdir = state_dir()
    now = datetime.now(JST)

    if a.show:
        print(json.dumps(_read(sdir / "pending.json", {"items": []}), ensure_ascii=False, indent=1))
        return 0
    if a.ack:
        pend = _read(sdir / "pending.json", {"items": []})
        keep = [i for i in pend["items"] if i["id"] not in set(a.ack)]
        _write(sdir / "pending.json", {"items": keep})
        print(json.dumps({"acked": len(pend["items"]) - len(keep)}))
        return 0
    try:
        cfg = load_config(a.config)
        if a.dry_run:
            since = date.fromisoformat(a.since) if a.since else (now - timedelta(days=180)).date()
            until = date.fromisoformat(a.until) if a.until else None
            res = run(cfg, since, until, a.min_score)
            print(json.dumps(res, ensure_ascii=False, indent=1))
            return 0
        st = _read(sdir / "state.json", {})
        since = (date.fromisoformat(a.since) if a.since else
                 date.fromisoformat(st["last_day"]) - timedelta(days=1) if st.get("last_day") else
                 (now - timedelta(days=3)).date())
        res = run(cfg, since, None, a.min_score)
    except Exception as e:  # 読めない時は「当たりなし」にしない
        if a.dry_run:
            print(json.dumps({"error": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
            return 2
        _write(sdir / "failure.json", {"at": now.isoformat(timespec="seconds"), "reason": f"{type(e).__name__}: {e}"})
        print(json.dumps({"error": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
        return 2
    seen = _read(sdir / "seen_keys.json", {})  # 物件|号室 → 最後に見た日時
    pend = _read(sdir / "pending.json", {"items": []})
    new = []
    for g in res["groups"]:
        last = seen.get(g["key"])
        if last and (datetime.fromisoformat(g["first_at"]) - datetime.fromisoformat(last)).days <= REPEAT_DAYS:
            seen[g["key"]] = max(last, g["last_at"])
            continue
        g["id"] = g["first_id"]
        new.append(g)
        seen[g["key"]] = g["last_at"]
    pend["items"].extend(new)
    _write(sdir / "pending.json", pend)
    _write(sdir / "seen_keys.json", seen)
    _write(sdir / "state.json", {"last_day": now.date().isoformat(), "last_run": now.isoformat(timespec="seconds"),
                                 "scanned": res["scanned"]})
    (sdir / "failure.json").unlink(missing_ok=True)
    print(json.dumps({"new": new, "scanned": res["scanned"]}, ensure_ascii=False, indent=1))
    return 0 if new else 1


if __name__ == "__main__":
    sys.exit(main())
