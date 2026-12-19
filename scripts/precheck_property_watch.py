#!/usr/bin/env python3
"""Orca 定時「業者サイトの見回り」（004 ワムウ）の事前チェック。

何を見るか（台帳）: config/property_watch_sites.yaml の status: active のサイトだけ見る。
  今読めるのは techpro（公開JSON）と rita（公開HTML）。active なのに読み方が無いサイトは error に出す。
見た物件の記録: ~/.jarvis_reports/property_watch_seen.json（本人の手元。リポに入れない）。

終了コード: 0=AIを起こす（新着あり／値下げで再判定の物件あり／サイトや台帳が読めない・形が変わった）
            1=見送り
最後の行（自動化が先頭を読む。先頭の形は変えない）:
  seen=<見た件数> new=<新しい件数> [error=<site,...>] price_changed=<件数> recheck=<件数> no_price=<件数> dup=<件数>
  - price_changed: 前に読んだ値段（万円）と今回が違う物件の数。
  - recheck: decision が skip で recheck_if があり、値段が下がった物件の数（前の判断が変わり得る物）。
  - no_price / dup: 値段が読めなかった件数・同じサイトで同じキーが重なった件数（物件の数とは別に数える）。

使い方:
  python3 scripts/precheck_property_watch.py            # 読むだけ（何も書かない。従来どおり）
  python3 scripts/precheck_property_watch.py --write    # 記録の items を更新する（first_seen/last_seen/値段）
  python3 scripts/precheck_property_watch.py --set-decision tp:123 skip \\
      --skip-reason "利回りが基準未満" --recheck-if "値下げで利回りが基準を超えたら"   # 判断を1件書く
  オプション: --seen <記録のパス> --sites <台帳のパス>

記録の形（後方互換。"seen"・"note"・"last_run" はそのまま残す）:
  {"seen": [<キー>...], "note": ..., "last_run": ...,
   "items": {"<キー>": {"first_seen": "YYYY-MM-DD"|null, "last_seen": "YYYY-MM-DD"|null,
             "price_man": 数値|null, "price_history": [{"date": .., "price_man": ..}],
             "decision": "pass"|"skip"|null, "skip_reason": "1行"|null, "recheck_if": "1行"|null}}}
  - "seen" は「AIが見て扱った物件」の印。この台本は seen を増やさない（new の判定は従来どおり seen と比べる）。
  - 旧形式（seen だけ）は読む時に items へ移す（first_seen は不明なので null、値段は次に読んだ時に入る）。
  - 同じ物件の見方はサイト内のキーだけ（tp:<id>・rita:s_r_<番号>）。値段は同一性に使わない。
  - 値段が読めなかったサイトの物件は値段を変えない。読めなかったサイトの物件は last_seen も変えない。

会員限定（画像セルに「会員限定」の札がある物）は除く。除けない形に変わった時は含まれる。
AIを呼ばない・外へ送らない。標準ライブラリのみ（PyYAML があれば使う）。全体60秒以内。
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SITES = ROOT / "config/property_watch_sites.yaml"
DEFAULT_SEEN = Path.home() / ".jarvis_reports/property_watch_seen.json"
DEADLINE = time.monotonic() + 55


def fetch(url, headers=None):
    left = max(3, DEADLINE - time.monotonic())
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=min(25, left)) as r:
        return r.read()


# ---------- 台帳 ----------

def _scalar(v):
    v = v.strip()
    if v in ("", "null", "~"):
        return None
    if v.startswith("[") and v.endswith("]"):
        return [_scalar(x) for x in v[1:-1].split(",") if x.strip()]
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    return v


def _parse_simple_yaml(text):
    """台帳の形（上の段の キー: 値 と sites の - キー: 値）だけを読む簡易版。"""
    out, cur_list, cur = {}, None, None
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].rstrip() if not raw.lstrip().startswith("#") else ""
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        body = line.strip()
        if indent == 0:
            k, _, v = body.partition(":")
            if not _:
                raise ValueError("台帳の形が違う: " + body[:40])
            if v.strip():
                out[k.strip()] = _scalar(v)
                cur_list = None
            else:
                cur_list = out[k.strip()] = []
            continue
        if cur_list is None:
            raise ValueError("台帳の形が違う: " + body[:40])
        if body.startswith("- "):
            cur = {}
            cur_list.append(cur)
            body = body[2:]
        if cur is None:
            raise ValueError("台帳の形が違う: " + body[:40])
        k, _, v = body.partition(":")
        if not _:
            raise ValueError("台帳の形が違う: " + body[:40])
        cur[k.strip()] = _scalar(v)
    return out


def _norm(v):
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, list):
        return [_norm(x) for x in v]
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items()}
    return v


def load_sites(path):
    """台帳を読む。読めない・形が違う時は例外（基準なしとは扱わない）。"""
    text = Path(path).read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
        d = yaml.safe_load(text)
    except ImportError:
        d = _parse_simple_yaml(text)
    d = _norm(d)
    if not isinstance(d, dict) or not isinstance(d.get("sites"), list):
        raise ValueError("台帳に sites が無い")
    for s in d["sites"]:
        if not isinstance(s, dict) or not s.get("id") or not s.get("status"):
            raise ValueError("台帳のサイトに id / status が無い")
    return d


def active_sites(ledger):
    return [s for s in ledger["sites"] if s.get("status") == "active"]


# ---------- 記録 ----------

def _blank_item():
    return {"first_seen": None, "last_seen": None, "price_man": None, "price_history": [],
            "decision": None, "skip_reason": None, "recheck_if": None}


def load_record(path):
    """記録を読む。旧形式（list / seen だけ）も読み、seen のキーを items へ移す（メモリ上）。"""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if isinstance(d, list):
        d = {"seen": d}
    if not isinstance(d, dict):
        d = {}
    seen = d.get("seen", [])
    if isinstance(seen, dict):
        seen = list(seen)
    if not isinstance(seen, list):
        seen = []
    d["seen"] = [str(x) for x in seen]
    items = d.get("items")
    if not isinstance(items, dict):
        items = {}
    for k in d["seen"]:
        if k not in items:
            items[k] = _blank_item()
    for k, v in list(items.items()):
        if not isinstance(v, dict):
            v = {}
        items[k] = {**_blank_item(), **v}
    d["items"] = items
    return d


def load_seen(path):
    return set(load_record(path)["seen"])


def save_record(path, rec):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, path)


# ---------- サイトの読み方 ----------

def parse_price_man(text):
    """'4,300万円'→4300、'2億5,800万円'→25800、'3億円'→30000。読めなければ None。"""
    if text is None:
        return None
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return text
    t = str(text).replace(",", "").replace("，", "").strip()
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)億)?(?:(\d+(?:\.\d+)?)万)?円?", t)
    if not m or not (m.group(1) or m.group(2)):
        try:
            return float(t) if "." in t else int(t)
        except ValueError:
            return None
    v = float(m.group(1) or 0) * 10000 + float(m.group(2) or 0)
    return int(v) if v == int(v) else v


def read_techpro(site):
    """(キー→値段 の dict, 重なり件数)。"""
    d = json.loads(fetch(site["url"]).decode("utf-8"))
    rows = d if isinstance(d, list) else next((v for v in d.values() if isinstance(v, list)), [])
    prefs = set(site.get("prefectures") or [])
    out, dup = {}, 0
    for x in rows:
        if not (isinstance(x, dict) and x.get("id") and x.get("pref") in prefs):
            continue
        k = f"{site.get('key_prefix', 'tp')}:{x['id']}"
        if k in out:
            dup += 1
        out[k] = parse_price_man(x.get("price"))
    return out, dup


def read_rita(site):
    html = fetch(site["url"], {"User-Agent": "Mozilla/5.0"}).decode("cp932", errors="replace")
    pre = site.get("key_prefix", "rita")
    keys, dup = [], 0
    for cell in re.findall(r"<td[^>]*>(.*?)</td>", html, flags=re.S):
        if "会員限定" in cell:
            continue
        keys.extend(f"{pre}:{m}" for m in re.findall(r"(s_r_\d+)/index", cell))
    # 値段: 画像の行（キーが並ぶ）の後に同じ順で値段のセルが並ぶ。順に組にする。
    prices, queue, ok = {}, [], True
    for m in re.finditer(r"(s_r_\d+)/index|shosai_yachin\">([^<]*)<", html):
        if m.group(1):
            queue.append(f"{pre}:{m.group(1)}")
        elif queue:
            prices[queue.pop(0)] = parse_price_man(m.group(2))
        else:
            ok = False
    if queue or not ok:
        prices = {}  # 組がずれた時は値段を信用しない（no_price に数える）
    out = {}
    for k in keys:
        if k in out:
            dup += 1
        out[k] = prices.get(k)
    return out, dup


READERS = {"techpro": read_techpro, "rita": read_rita}


# ---------- 更新 ----------

def apply_observations(items, observed, today):
    """observed: キー→値段|None。items を直し、(price_changed, recheck) を返す。"""
    changed = recheck = 0
    for k, price in observed.items():
        it = items.get(k)
        if it is None:
            it = items[k] = _blank_item()
            it["first_seen"] = today
        it["last_seen"] = today
        if price is None:
            continue
        prev = it.get("price_man")
        if prev != price:
            hist = it.get("price_history")
            if not isinstance(hist, list):
                hist = it["price_history"] = []
            hist.append({"date": today, "price_man": price})
            it["price_man"] = price
            if prev is not None:
                changed += 1
                if price < prev and it.get("decision") == "skip" and it.get("recheck_if"):
                    recheck += 1
    return changed, recheck


def run(seen_path, sites_path, write=False, today=None, readers=None):
    """1回見回る。(最後の行, 終了コード) を返す。"""
    readers = READERS if readers is None else readers
    today = today or date.today().isoformat()
    try:
        ledger = load_sites(sites_path)
    except Exception:
        return "seen=0 new=0 error=sites_config price_changed=0 recheck=0 no_price=0 dup=0", 0
    rec = load_record(seen_path)
    seen_prev = set(rec["seen"])
    observed, errors, dup = {}, [], 0
    for site in active_sites(ledger):
        fn = readers.get(site["id"])
        try:
            if fn is None:
                raise LookupError("読み方が無い")
            got, d = fn(site)
            if not got:
                errors.append(site["id"])
            observed.update(got)
            dup += d
        except Exception:
            errors.append(site["id"])
    keys = set(observed)
    new = keys - seen_prev
    changed, recheck = apply_observations(rec["items"], observed, today)
    no_price = sum(1 for v in observed.values() if v is None)
    if write:
        save_record(seen_path, rec)
    line = f"seen={len(keys)} new={len(new)}"
    if errors:
        line += " error=" + ",".join(errors)
    line += f" price_changed={changed} recheck={recheck} no_price={no_price} dup={dup}"
    return line, 0 if (new or errors or recheck) else 1


def set_decision(seen_path, key, decision, skip_reason=None, recheck_if=None):
    rec = load_record(seen_path)
    it = rec["items"].setdefault(key, _blank_item())
    it["decision"] = None if decision == "none" else decision
    it["skip_reason"] = skip_reason if decision == "skip" else None
    it["recheck_if"] = recheck_if if decision == "skip" else None
    save_record(seen_path, rec)


def main(argv=None):
    ap = argparse.ArgumentParser(description="業者サイトの見回りの事前チェック")
    ap.add_argument("--seen", default=str(DEFAULT_SEEN))
    ap.add_argument("--sites", default=str(DEFAULT_SITES))
    ap.add_argument("--write", action="store_true", help="記録の items を更新する（既定は読むだけ）")
    ap.add_argument("--set-decision", nargs=2, metavar=("KEY", "DECISION"),
                    help="判断を1件書く。DECISION は pass / skip / none")
    ap.add_argument("--skip-reason")
    ap.add_argument("--recheck-if")
    a = ap.parse_args(argv)
    if a.set_decision:
        key, dec = a.set_decision
        if dec not in ("pass", "skip", "none"):
            ap.error("DECISION は pass / skip / none")
        set_decision(a.seen, key, dec, a.skip_reason, a.recheck_if)
        print(f"decision {key}={dec}")
        return 0
    line, code = run(a.seen, a.sites, write=a.write)
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
