#!/usr/bin/env python3
"""Orca 定時「業者サイトの見回り」（004 ワムウ）の事前チェック。

何を見るか（台帳）: config/property_watch_sites.yaml の status: active と、試行中（status: trial で
  trial_until を過ぎていない）のサイトだけ見る。読めるのは techpro（公開JSON）・rita（公開HTML）・
  chunichi_home（公開HTML、ページ送りあり）。読み方が無いサイトは error に出す。
中日ホーム（chunichi_home）: キーは chh:<物件ID>。収益系だけ物件として数え、戸建・土地は一覧の件数だけ。
  詳細ページは新着か値段が変わった物だけ読み、満室時利回り（yield_full）と現況利回り（yield_current）を
  分けて items に残す（ほかに kind・updated_on＝情報更新日）。該当0件は失敗にしない（一覧の形が違う時だけ失敗）。
試行（status: trial）: 初回 --write の時に今ある物件を基準（trials.<id>.baseline_keys）として残し、新着に数えない。
  回ごとに trials.<id>.runs.<日付> へ 読めたか・一覧の件数・収益系の件数・新着・利回り基準以上・重複・材料不足 を残す。
  --trial-report <id> で 読めた回・失敗回・新着・基準以上・重複・材料不足 と合格の線を出す:
  読めた回が trial_min_reads（既定10）未満なら保留／ほかの入口に無い基準通過が1件以上で継続／0件なら外す。
  「ほかの入口に無いか」は --set-other-source <キー> no|yes で人かAIが記す（サイトをまたぐ照合は作らない）。
見た物件の記録: ~/.jarvis_reports/property_watch_seen.json（本人の手元。リポに入れない）。

終了コード: 0=AIを起こす（新着あり／値下げで再判定の物件あり／サイトや台帳が読めない・形が変わった）
            1=見送り
最後の行（自動化が先頭を読む。先頭の形は変えない）:
  seen=<見た件数> new=<新しい件数> [error=<site,...>] price_changed=<件数> recheck=<件数> no_price=<件数> dup=<件数>
       [trial=<id>:listed=<一覧の件数>,revenue=<収益系>,new=<新着>,ge13=<満室想定13%以上> | trial=<id>:error]
  - price_changed: 前に読んだ値段（万円）と今回が違う物件の数。
  - recheck: decision が skip で recheck_if があり、値段が下がった物件の数（前の判断が変わり得る物）。
  - no_price / dup: 値段が読めなかった件数・同じサイトで同じキーが重なった件数（物件の数とは別に数える）。

使い方:
  python3 scripts/precheck_property_watch.py            # 読むだけ（何も書かない。従来どおり）
  python3 scripts/precheck_property_watch.py --write    # 記録の items を更新する（first_seen/last_seen/値段）
  python3 scripts/precheck_property_watch.py --set-decision tp:123 skip \\
      --skip-reason "利回りが基準未満" --recheck-if "値下げで利回りが基準を超えたら"   # 判断を1件書く
  python3 scripts/precheck_property_watch.py --trial-report chunichi_home   # 試行の集計（読むだけ）
  python3 scripts/precheck_property_watch.py --set-other-source chh:000000-1 no   # ほかの入口に無かった
  オプション: --seen <記録のパス> --sites <台帳のパス>
  ※ 試行の回の数は --write の回だけ残る。定時は --write 付きで動かす。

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


def active_sites(ledger, today=None):
    """active と、試行中（status: trial で trial_until が過ぎていない）のサイト。"""
    today = today or date.today().isoformat()
    out = []
    for s in ledger["sites"]:
        if s.get("status") == "active":
            out.append(s)
        elif s.get("status") == "trial" and (not s.get("trial_until") or today <= str(s["trial_until"])):
            out.append(s)
    return out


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


def read_techpro(site, ctx=None):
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


def read_rita(site, ctx=None):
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


NON_REVENUE_WORDS = ("土地", "戸建")  # 中日ホーム: これを含む種別は一覧の件数だけ数える
DETAIL_MAX = 20  # 1回で読む詳細ページの上限


def _cell_text(v):
    import html as _html
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", "", v))).strip()


def parse_percent(text):
    m = re.search(r"(\d+(?:\.\d+)?)\s*[%％]", text or "")
    return float(m.group(1)) if m else None


def parse_chunichi_list(html):
    """一覧1ページ → (該当物件数, [{id, kind, price_man}])。形が違えば例外。"""
    m = re.search(r'該当物件数</span><span class="count">([\d,]+)</span>', html)
    if not m:
        raise ValueError("該当物件数が無い")
    total = int(m.group(1).replace(",", ""))
    rows = []
    for b in html.split('<div class="result-item">')[1:]:
        mid = re.search(r'/sale/detail/(\d+-\d+)"', b)
        mkind = re.search(r'crui_name">([^<]*)<', b)
        if not mid or not mkind:
            raise ValueError("一覧の行の形が違う")
        mp = re.search(r'class="kakaku">.*?<dd[^>]*>(.*?)</dd>', b, flags=re.S)
        rows.append({"id": mid.group(1), "kind": _cell_text(mkind.group(1)),
                     "price_man": parse_price_man(_cell_text(mp.group(1))) if mp else None})
    return total, rows


def parse_chunichi_detail(html):
    """詳細ページ → 種別・満室時利回り・現況利回り・情報更新日。"""
    pairs = {}
    for k, v in re.findall(r"<th[^>]*>(.*?)</th>\s*<td[^>]*>(.*?)</td>", html, flags=re.S):
        pairs.setdefault(_cell_text(k).replace(" ", ""), _cell_text(v))
    if "価格" not in pairs:
        raise ValueError("詳細の形が違う")
    upd = re.search(r"(\d{4})/(\d{1,2})/(\d{1,2})", pairs.get("情報更新日", ""))
    return {"kind": pairs.get("物件種別") or None,
            "yield_full": parse_percent(pairs.get("満室時利回り")),
            "yield_current": parse_percent(pairs.get("現況利回り")),
            "updated_on": "%s-%02d-%02d" % (upd.group(1), int(upd.group(2)), int(upd.group(3))) if upd else None}


def is_revenue(kind):
    return bool(kind) and not any(w in kind for w in NON_REVENUE_WORDS)


def read_chunichi(site, ctx=None):
    """中日ホーム。収益系だけキーにし、戸建・土地は一覧の件数だけ。詳細は新着か値段が変わった物だけ読む。"""
    ctx = ctx or {}
    items = ctx.get("items", {})
    pre = site.get("key_prefix", "chh")
    base = site["url"]
    sep = "&" if "?" in base else "?"
    rows, total, page = {}, None, 1
    dup = 0
    while page <= 10:
        html = fetch(f"{base}{sep}limit=90&page={page}", {"User-Agent": "Mozilla/5.0"}).decode("utf-8", errors="replace")
        t, got = parse_chunichi_list(html)
        total = t if total is None else total
        if not got:
            break
        for r in got:
            if r["id"] in rows:
                dup += 1
            rows[r["id"]] = r
        if len(rows) >= total:
            break
        page += 1
    if len(rows) < total:
        raise ValueError("一覧を読み切れない")
    out, details, no_material, reads = {}, {}, 0, 0
    for r in rows.values():
        if not is_revenue(r["kind"]):
            continue
        k = f"{pre}:{r['id']}"
        out[k] = r["price_man"]
        it = items.get(k) or {}
        need = (k not in items or it.get("price_man") != r["price_man"] or "yield_full" not in it)
        det = {"kind": r["kind"]}
        if need and reads < DETAIL_MAX:
            reads += 1
            try:
                det.update(parse_chunichi_detail(fetch(
                    f"{site.get('detail_url', 'https://www.chunichi-home.co.jp/sale/detail/')}{r['id']}",
                    {"User-Agent": "Mozilla/5.0"}).decode("utf-8", errors="replace")))
                det["kind"] = det.get("kind") or r["kind"]
            except Exception:
                det["detail_error"] = True
        elif need:
            det["detail_error"] = True
        if (det.get("detail_error") or r["price_man"] is None
                or (need and det.get("yield_full") is None)):
            no_material += 1
        details[k] = det
    meta = {"listed": total, "revenue": len(out), "details": details,
            "no_material": no_material, "empty_ok": True}
    return out, dup, meta


READERS = {"techpro": read_techpro, "rita": read_rita, "chunichi_home": read_chunichi}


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


def _trial_update(rec, site, today, got, dup, meta, ok, seen_prev):
    """試行中サイトの基準スナップショットと回の記録。返り値は基準のキー集合と表示用の文字。"""
    trials = rec.setdefault("trials", {})
    tr = trials.get(site["id"])
    if not isinstance(tr, dict):
        tr = None
    if tr is None or tr.get("baseline_keys") is None:
        if not ok:
            # 基準が取れるまでは試行を始めない（失敗の回だけ残す）
            tr = tr or {"site": site["id"], "started": None, "until": site.get("trial_until"),
                        "baseline_on": None, "baseline_keys": None, "runs": {}}
            tr["runs"][today] = {"ok": False}
            trials[site["id"]] = tr
            return set(), f"trial={site['id']}:error"
        tr = {"site": site["id"], "started": today, "until": site.get("trial_until"),
              "baseline_on": today, "baseline_keys": sorted(got),
              "runs": (tr or {}).get("runs", {})}
        trials[site["id"]] = tr
        for k in got:
            rec["items"].setdefault(k, _blank_item())["trial_baseline"] = True
    tr["until"] = site.get("trial_until")
    base = set(tr["baseline_keys"])
    if not ok:
        tr["runs"][today] = {"ok": False}
        return base, f"trial={site['id']}:error"
    ymin = float(site.get("trial_yield_min") or 13)
    new = [k for k in got if k not in base and k not in seen_prev]
    ge = [k for k in new if (rec["items"].get(k, {}).get("yield_full") or 0) >= ymin]
    tr["runs"][today] = {"ok": True, "listed": meta.get("listed"), "revenue": len(got),
                         "new": len(new), "ge_yield_min": len(ge), "dup": dup,
                         "no_material": meta.get("no_material", 0)}
    return base, (f"trial={site['id']}:listed={meta.get('listed')},revenue={len(got)},"
                  f"new={len(new)},ge{int(ymin)}={len(ge)}")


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
    ctx = {"items": rec["items"], "today": today}
    observed, errors, dup, results = {}, [], 0, []
    for site in active_sites(ledger, today):
        fn = readers.get(site["id"])
        got, d, meta, ok = {}, 0, {}, True
        try:
            if fn is None:
                raise LookupError("読み方が無い")
            res = fn(site, ctx)
            got, d = res[0], res[1]
            meta = res[2] if len(res) > 2 else {}
            if not got and not meta.get("empty_ok"):
                ok = False
        except Exception:
            ok = False
        if not ok:
            errors.append(site["id"])
        observed.update(got)
        dup += d
        results.append((site, got, d, meta, ok))
    changed, recheck = apply_observations(rec["items"], observed, today)
    baseline, notes = set(), []
    for site, got, d, meta, ok in results:
        for k, det in meta.get("details", {}).items():
            rec["items"].setdefault(k, _blank_item()).update(det)
        if site.get("status") == "trial":
            b, note = _trial_update(rec, site, today, got, d, meta, ok, seen_prev)
            baseline |= b
            notes.append(note)
    keys = set(observed)
    new = keys - seen_prev - baseline
    no_price = sum(1 for v in observed.values() if v is None)
    if write:
        save_record(seen_path, rec)
    line = f"seen={len(keys)} new={len(new)}"
    if errors:
        line += " error=" + ",".join(errors)
    line += f" price_changed={changed} recheck={recheck} no_price={no_price} dup={dup}"
    if notes:
        line += " " + " ".join(notes)
    return line, 0 if (new or errors or recheck) else 1


# ---------- 試行の集計 ----------

def trial_report(seen_path, sites_path, site_id, today=None):
    """試行の数と合格の線。(表示する行の list, 判定) を返す。"""
    today = today or date.today().isoformat()
    ledger = load_sites(sites_path)
    site = next((s for s in ledger["sites"] if s.get("id") == site_id), None)
    if site is None:
        raise LookupError("台帳に無いサイト: " + site_id)
    rec = load_record(seen_path)
    tr = rec.get("trials", {}).get(site_id)
    if not isinstance(tr, dict):
        return [f"{site_id}: 試行の記録が無い（--write で1回以上動かす）"], "保留"
    runs = tr.get("runs", {})
    ok_runs = sum(1 for r in runs.values() if r.get("ok"))
    ng_runs = sum(1 for r in runs.values() if not r.get("ok"))
    ymin = float(site.get("trial_yield_min") or 13)
    need = int(site.get("trial_min_reads") or 10)
    pre = site.get("key_prefix", site_id) + ":"
    start, until = tr.get("started"), tr.get("until") or site.get("trial_until")
    new = [k for k, it in rec["items"].items()
           if k.startswith(pre) and not it.get("trial_baseline")
           and it.get("first_seen") and (not start or it["first_seen"] >= start)
           and (not until or it["first_seen"] <= until)]
    ge = [k for k in new if (rec["items"][k].get("yield_full") or 0) >= ymin]
    unique = [k for k in ge if rec["items"][k].get("other_source") == "no"]
    unknown = [k for k in ge if rec["items"][k].get("other_source") not in ("yes", "no")]
    dup = sum(int(r.get("dup") or 0) for r in runs.values())
    nomat = sum(int(r.get("no_material") or 0) for r in runs.values())
    if ok_runs < need:
        verdict = f"保留（読めた回が{need}回未満）"
    elif unique:
        verdict = "継続（ほかの入口に無い基準通過あり）"
    elif unknown:
        verdict = "保留（基準通過のほかの入口の確認待ち）"
    else:
        verdict = "外す（基準通過0件）"
    if until and today <= str(until):
        verdict = "途中: " + verdict
    lines = [
        f"{site_id} 試行 {start}〜{until}（基準 {tr.get('baseline_on')}・{len(tr.get('baseline_keys') or [])}件は新着に数えない）",
        f"読めた回={ok_runs} 失敗回={ng_runs} 新着={len(new)} {int(ymin)}%以上(満室想定)={len(ge)}"
        f" うちほかの入口に無い={len(unique)} 未確認={len(unknown)} 重複={dup} 材料不足={nomat}",
        f"判定: {verdict}",
    ]
    return lines, verdict


def set_decision(seen_path, key, decision, skip_reason=None, recheck_if=None):
    rec = load_record(seen_path)
    it = rec["items"].setdefault(key, _blank_item())
    it["decision"] = None if decision == "none" else decision
    it["skip_reason"] = skip_reason if decision == "skip" else None
    it["recheck_if"] = recheck_if if decision == "skip" else None
    save_record(seen_path, rec)


def set_other_source(seen_path, key, value):
    rec = load_record(seen_path)
    rec["items"].setdefault(key, _blank_item())["other_source"] = None if value == "none" else value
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
    ap.add_argument("--set-other-source", nargs=2, metavar=("KEY", "YESNO"),
                    help="ほかの入口にも出ていたか。yes / no / none")
    ap.add_argument("--trial-report", metavar="SITE_ID", help="試行の数と合格の線を出す（読むだけ）")
    a = ap.parse_args(argv)
    if a.trial_report:
        lines, _ = trial_report(a.seen, a.sites, a.trial_report)
        print("\n".join(lines))
        return 0
    if a.set_other_source:
        key, v = a.set_other_source
        if v not in ("yes", "no", "none"):
            ap.error("YESNO は yes / no / none")
        set_other_source(a.seen, key, v)
        print(f"other_source {key}={v}")
        return 0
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
