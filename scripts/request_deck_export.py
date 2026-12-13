#!/usr/bin/env python3
"""依頼デッキ（アイテム492）のデータを書き出す。AI なし・読むだけ。

出力: ~/.jarvis_state/request_deck/deck.json（Mac の中だけ。リポに置かない）
  Orca の右の欄のプラグイン apps/orca-request-deck/ はこのファイルだけを読む。
  後で Stream Deck を買えば、同じ deck.json をキーに出せる（1キー＝1アイテムか1物件）。

読むもの（どれも書き込まない）:
  1) Orca のボットのアイテム ~/Library/Application Support/orca/bot-items.sqlite
     （読み取り専用で開く。閉じていない needs_you・working・waiting・planned だけ）
  2) ボットの名前 `orca bot list --json`（取れない時は前回の写し bots_cache.json）
  3) Supabase kurashift_re_deals の「動いている物件」（Jarvis の .env の鍵で読む。値は出さない）

区分（ページ）はボットの番号で振る。振り分けの表は下の定数。
  ~/.jarvis_state/request_deck/categories.json があれば上書きする（形は DEFAULT_RULES と同じ）。

標準出力・ログには件数だけを出す（物件名・金額・題は出さない）。

使い方:
  python3 scripts/request_deck_export.py            # 書き出す
  python3 scripts/request_deck_export.py --dry-run  # 書かずに件数だけ
  python3 scripts/request_deck_export.py --no-deals # 物件を読まない（鍵が無い時の確認）

終了コード: 0=全部読めた 2=一部だけ（片方が読めず、前回の値も無い）1=書き出し失敗
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------- 直しやすい定数

STATE_DIR = Path(os.environ.get("REQUEST_DECK_DIR") or Path.home() / ".jarvis_state" / "request_deck")
DECK_PATH = STATE_DIR / "deck.json"
CATEGORIES_OVERRIDE = STATE_DIR / "categories.json"
BOTS_CACHE = STATE_DIR / "bots_cache.json"
ITEMS_DB = Path(
    os.environ.get("ORCA_BOT_ITEMS_DB")
    or Path.home() / "Library" / "Application Support" / "orca" / "bot-items.sqlite"
)
DEALS_UI = (
    (os.environ.get("JARVIS_TRADE_DESK_URL") or "https://jarvis-trade-desk.vercel.app").rstrip("/")
    + "/realestate/deals"
)
ORCA_BIN_DIRS = ["/Applications/Orca.app/Contents/Resources/bin", str(Path.home() / ".local" / "bin")]

# 区分（タブ）。並びがタブの順。
CATEGORIES = [
    {"id": "buy", "label": "物件探し"},
    {"id": "ops", "label": "運営"},
    {"id": "money", "label": "お金"},
    {"id": "team", "label": "AIチーム"},
]

DEFAULT_RULES: dict[str, Any] = {
    # ボット名の先頭の3桁 → 区分。ここに無い番号は fallback。
    "bots": {
        "004": "buy",  # 大家業・買い進め（ワムウ）
        "100": "buy",  # 連絡・物件動向
        "500": "buy",  # 不動産パイプライン
        "003": "ops",  # 物件コンセプト・デザイン
        "005": "ops",  # 経営・税務・法務
        "600": "money",  # リソース・家計
        "006": "money",  # 投資・資産運用
    },
    "fallback": "team",
    # fallback（AIチーム）に入るアイテムでも、題にこの語があれば寄せる。上から順に見る。
    "keywords": [
        {"category": "buy", "words": ["117", "物件調査", "物件", "買付", "買い付け", "内見", "売買", "仕入"]},
        {"category": "money", "words": ["融資", "借入", "ローン", "金利", "銀行", "資金", "家計", "決済"]},
        {"category": "ops", "words": ["入居", "管理会社", "修繕", "退去", "家賃", "募集"]},
    ],
}

# アイテムの状態 → 表示の段階と「次の一手が誰か」
#   owner＝松野さん（橙）・ai＝AI（青）・other＝相手待ち（灰）・later＝予定（灰）
ITEM_STATUS = {
    "needs_you": {"stage": "松野さんの番", "next": "owner"},
    "working": {"stage": "AI作業中", "next": "ai"},
    "waiting": {"stage": "相手待ち", "next": "other"},
    "planned": {"stage": "予定", "next": "later"},
}
OPEN_ITEM_STATUSES = tuple(ITEM_STATUS)

# 物件の段階（第2弾: kurashift_re_deals.stage）→ 表示と「次の一手が誰か」。
#   内見・買付は松野さん、融資は相手（銀行）待ち、調べ中は AI。表は scripts/jarvis_deal_stage.py の STAGES と揃える。
DEAL_STAGE = {
    "candidate": {"stage": "候補", "next": "ai"},
    "inquiry": {"stage": "問い合わせ中", "next": "other"},
    "replied": {"stage": "返事あり", "next": "owner"},
    "researching": {"stage": "調べ中", "next": "ai"},
    "viewing": {"stage": "内見", "next": "owner"},
    "offer": {"stage": "買付", "next": "owner"},
    "loan": {"stage": "融資", "next": "other"},
    "closing": {"stage": "決済", "next": "owner"},
}
# この段階の物件は inquiry_status に関わらず「動いている物件」に入れる
DEAL_ACTIVE_STAGE = ("viewing", "offer", "loan", "closing")
STALE_DAYS = 14  # 同じ段階がこれ以上続いたら目立たせる

# stage が null の行の仮決め（第1弾。inquiry_status から）
DEAL_INQUIRY = {
    "awaiting_first_inquiry": {"stage": "候補", "next": "ai"},
    "awaiting_grok": {"stage": "調べ中", "next": "ai"},
    "awaiting_reply": {"stage": "問い合わせ中", "next": "other"},
    "sent": {"stage": "問い合わせ中", "next": "other"},
    "sending": {"stage": "問い合わせ中", "next": "other"},
    "has_reply": {"stage": "返事あり", "next": "owner"},
}
DEAL_ACTIVE_INQUIRY = ("awaiting_reply", "has_reply", "awaiting_grok", "awaiting_first_inquiry")
DEAL_CLOSED_STATUS = ("archived", "passed")

NEXT_ORDER = {"owner": 0, "ai": 1, "other": 2, "later": 3}
SHORT_LEN = 18

# ---------------------------------------------------------------- 共通


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def short_title(title: str, n: int = SHORT_LEN) -> str:
    t = re.sub(r"\s+", " ", title or "").strip()
    t = re.sub(r"^[【\[]?[0-9]{3}[】\]]?\s*", "", t)  # 先頭の「[117]」等は短縮では省く
    return t if len(t) <= n else t[: n - 1] + "…"


def load_rules() -> dict[str, Any]:
    rules = json.loads(json.dumps(DEFAULT_RULES))
    if CATEGORIES_OVERRIDE.exists():
        try:
            over = json.loads(CATEGORIES_OVERRIDE.read_text(encoding="utf-8"))
            if isinstance(over.get("bots"), dict):
                rules["bots"].update({str(k): str(v) for k, v in over["bots"].items()})
            if isinstance(over.get("keywords"), list):
                rules["keywords"] = over["keywords"]
            if isinstance(over.get("fallback"), str):
                rules["fallback"] = over["fallback"]
        except (OSError, ValueError) as e:  # 読めない上書きは使わない（黙らない）
            print(f"# categories.json を読めないので既定の表を使う: {type(e).__name__}", file=sys.stderr)
    return rules


def bot_code(name: str) -> str | None:
    m = re.search(r"([0-9]{3})", name or "")
    return m.group(1) if m else None


def classify_item(title: str, bot_name: str, rules: dict[str, Any]) -> str:
    code = bot_code(bot_name)
    cat = rules["bots"].get(code or "", None)
    if cat:
        return cat
    for rule in rules.get("keywords", []):
        if any(w and w in (title or "") for w in rule.get("words", [])):
            return str(rule.get("category") or rules["fallback"])
    return rules["fallback"]


# ---------------------------------------------------------------- 1) ボット名


def read_bot_names() -> tuple[dict[str, str], str]:
    env = dict(os.environ)
    env["PATH"] = ":".join(ORCA_BIN_DIRS + [env.get("PATH", "")])
    try:
        out = subprocess.run(
            ["orca", "bot", "list", "--json"], capture_output=True, text=True, timeout=30, env=env
        )
        if out.returncode == 0:
            data = json.loads(out.stdout)
            if isinstance(data, dict):
                data = data.get("result", data)
                data = data.get("bots", data) if isinstance(data, dict) else data
            names = {str(b["id"]): str(b.get("name") or "") for b in data if isinstance(b, dict) and b.get("id")}
            if names:
                BOTS_CACHE.parent.mkdir(parents=True, exist_ok=True)
                BOTS_CACHE.write_text(json.dumps(names, ensure_ascii=False, indent=1), encoding="utf-8")
                return names, "orca"
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    if BOTS_CACHE.exists():
        try:
            return json.loads(BOTS_CACHE.read_text(encoding="utf-8")), "cache"
        except (OSError, ValueError):
            pass
    return {}, "none"


# ---------------------------------------------------------------- 2) アイテム


def open_items_db(path: Path) -> sqlite3.Connection:
    """読み取り専用で開く。mode=ro が開けない環境（共有メモリが作れない等）は immutable で開く。"""
    q = urllib.parse.quote(str(path))
    try:
        conn = sqlite3.connect(f"file:{q}?mode=ro", uri=True, timeout=5)
        conn.execute("select 1 from items limit 1")
        return conn
    except sqlite3.Error:
        conn = sqlite3.connect(f"file:{q}?mode=ro&immutable=1", uri=True, timeout=5)
        conn.execute("select 1 from items limit 1")
        return conn


def read_items(rules: dict[str, Any], bot_names: dict[str, str]) -> list[dict[str, Any]]:
    conn = open_items_db(ITEMS_DB)
    try:
        marks = ",".join("?" for _ in OPEN_ITEM_STATUSES)
        rows = conn.execute(
            f"""select number, owner_bot_id, title, status, last_activity_at, updated_at, snoozed_until
                  from items where status in ({marks})
                 order by last_activity_at desc""",
            OPEN_ITEM_STATUSES,
        ).fetchall()
    finally:
        conn.close()
    keys = []
    now_ms = int(time.time() * 1000)
    for number, bot_id, title, status, last_at, updated_at, snoozed in rows:
        meta = ITEM_STATUS[status]
        bot_name = bot_names.get(bot_id, "")
        keys.append(
            {
                "key": f"item:{number}",
                "kind": "item",
                "number": int(number),
                "category": classify_item(title, bot_name, rules),
                "title": title,
                "short": short_title(title),
                "status": status,
                "stage": meta["stage"],
                "next": meta["next"],
                "bot_id": bot_id,
                "bot_code": bot_code(bot_name),
                "bot_name": bot_name,
                "updated_at": int(last_at or updated_at or 0),
                "snoozed": bool(snoozed and int(snoozed) > now_ms),
                "url": f"orca://bot/{bot_id}?botItem={int(number)}",
            }
        )
    return keys


# ---------------------------------------------------------------- 3) 物件


def deal_stage(inquiry: str | None, stage: str | None = None) -> dict[str, str]:
    """stage（第2弾の欄）を優先。無い行は inquiry_status からの仮決め。"""
    if stage in DEAL_STAGE:
        return DEAL_STAGE[stage]
    return DEAL_INQUIRY.get(inquiry or "", {"stage": "候補", "next": "ai"})


def days_in_stage(stage_updated_at: str | None, now: datetime | None = None) -> int | None:
    """stage_updated_at から何日か。無い・読めない時は None。"""
    if not stage_updated_at:
        return None
    try:
        t = datetime.fromisoformat(str(stage_updated_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return max(0, ((now or datetime.now(timezone.utc)) - t).days)


def read_deals() -> list[dict[str, Any]]:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or ""
    if not url or not key:
        raise RuntimeError("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が無い")
    params = {
        "select": "id,title,status,inquiry_status,owner_handed_on,price_man,area,updated_at,stage,stage_updated_at",
        "or": "(owner_handed_on.not.is.null,inquiry_status.in.(" + ",".join(DEAL_ACTIVE_INQUIRY) + "),stage.in.(" + ",".join(DEAL_ACTIVE_STAGE) + "))",
        "status": "not.in.(" + ",".join(DEAL_CLOSED_STATUS) + ")",
        "order": "updated_at.desc",
        "limit": "200",
    }
    req = urllib.request.Request(
        f"{url}/rest/v1/kurashift_re_deals?{urllib.parse.urlencode(params, safe='(),.')}",
        headers={"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as res:  # noqa: S310 (固定の https)
        rows = json.load(res)
    keys = []
    for r in rows:
        if r.get("stage") == "passed":  # 段階が見送りなら出さない（status が追いついていなくても）
            continue
        meta = deal_stage(r.get("inquiry_status"), r.get("stage"))
        days = days_in_stage(r.get("stage_updated_at"))
        title = str(r.get("title") or "（名前なし）")
        updated = r.get("updated_at") or ""
        try:
            updated_ms = int(datetime.fromisoformat(updated.replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            updated_ms = 0
        keys.append(
            {
                "key": f"deal:{r['id']}",
                "kind": "deal",
                "category": "buy",
                "title": title,
                "short": short_title(title),
                "status": r.get("status"),
                "inquiry_status": r.get("inquiry_status"),
                "stage": meta["stage"],
                "stage_key": r.get("stage"),
                "days_in_stage": days,
                "stale": bool(days is not None and days >= STALE_DAYS),
                "next": meta["next"],
                "owner_handed": bool(r.get("owner_handed_on")),
                "price_man": r.get("price_man"),
                "area": r.get("area"),
                "updated_at": updated_ms,
                "url": f"{DEALS_UI}?deal={urllib.parse.quote(str(r['id']))}",
            }
        )
    return keys


# ---------------------------------------------------------------- まとめ


def previous_keys(kind: str) -> list[dict[str, Any]] | None:
    """片方が読めない時は、前回の deck.json の同じ種類を残す（消して空に見せない）。"""
    try:
        prev = json.loads(DECK_PATH.read_text(encoding="utf-8"))
        return [k for k in prev.get("keys", []) if k.get("kind") == kind]
    except (OSError, ValueError):
        return None


def build(no_deals: bool) -> tuple[dict[str, Any], int]:
    rules = load_rules()
    bot_names, bot_src = read_bot_names()
    sources: dict[str, Any] = {"bots": {"from": bot_src, "count": len(bot_names)}}
    keys: list[dict[str, Any]] = []
    partial = False

    for kind, reader in (("item", lambda: read_items(rules, bot_names)), ("deal", read_deals)):
        name = "items" if kind == "item" else "deals"
        if kind == "deal" and no_deals:
            sources[name] = {"ok": False, "skipped": True}
            continue
        try:
            got = reader()
            keys += got
            sources[name] = {"ok": True, "count": len(got)}
        except Exception as e:  # noqa: BLE001 片方が落ちても、もう片方は出す
            prev = previous_keys(kind)
            keys += prev or []
            sources[name] = {
                "ok": False,
                "error": type(e).__name__,
                "stale_kept": len(prev or []),
            }
            partial = partial or not prev

    keys.sort(key=lambda k: (NEXT_ORDER.get(k["next"], 9), -int(k.get("updated_at") or 0)))
    counts = {
        "owner_turn": sum(1 for k in keys if k["next"] == "owner" and not k.get("snoozed")),
        "by_category": {
            c["id"]: {
                "total": sum(1 for k in keys if k["category"] == c["id"]),
                "owner_turn": sum(
                    1 for k in keys if k["category"] == c["id"] and k["next"] == "owner" and not k.get("snoozed")
                ),
            }
            for c in CATEGORIES
        },
    }
    deck = {
        "version": 1,
        "generated_at": now_iso(),
        "generated_at_ms": int(time.time() * 1000),
        "categories": CATEGORIES,
        "sources": sources,
        "counts": counts,
        "keys": keys,
    }
    return deck, (2 if partial else 0)


def deal_stage_counts(keys: list[dict[str, Any]]) -> dict[str, int]:
    """物件の段階ごとの件数（件数だけ。stage の欄が無い行は「仮決め」）。"""
    out: dict[str, int] = {}
    for k in keys:
        if k.get("kind") != "deal":
            continue
        name = k.get("stage_key") or "(null→仮決め)" + str(k.get("stage"))
        out[name] = out.get(name, 0) + 1
    return out


def write_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".deck.", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="書かずに件数だけ出す")
    ap.add_argument("--no-deals", action="store_true", help="物件（Supabase）を読まない")
    args = ap.parse_args()
    deck, rc = build(args.no_deals)
    summary = {
        "at": deck["generated_at"],
        "sources": deck["sources"],
        "owner_turn": deck["counts"]["owner_turn"],
        "by_category": deck["counts"]["by_category"],
        "deal_stages": deal_stage_counts(deck["keys"]),
    }
    if not args.dry_run:
        try:
            write_atomic(DECK_PATH, deck)
        except OSError as e:
            print(f"# deck.json を書けない: {type(e).__name__}", file=sys.stderr)
            return 1
        summary["wrote"] = str(DECK_PATH)
    print(json.dumps(summary, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
