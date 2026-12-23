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
  python3 scripts/request_deck_export.py --push     # 書き出した後、アイテムの分だけを画面（KPI のキー盤）へ写す

--push（アイテム592・KPI ボードのキー盤）: Supabase の sync_meta の1行（key=kpi_key_board）を上書きする。
  写すのはアイテムだけ（物件は写さない）。1件につき 番号・短い題（18字）・状態・ボットの番号と ID・最後の動きの時刻・先送り中か。
  長い題・ボットの名前・物件・金額は写さない。アイテムが読めなかった回は写さない（前の写しを空で上書きしない）。
  写せなくても終了コードは変えない（deck.json は書けているため）。理由は標準エラーに種類だけ出す。
  --dry-run と一緒の時は写さず、写す件数だけ出す。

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

# ---------------------------------------------------------------- 状態キー・場面・まとめ押し（アイテム519）
# Stream Deck の作りから3つ: ①キーが今の状態を色と数で出す ②時間帯で上に出すキーを替える ③毎日同じ順の物を1キーに。
# 数はすでにある記録から取る（手で書く台帳は増やさない）。

REPO = Path(__file__).resolve().parents[1]
DASHBOARD = (os.environ.get("JARVIS_DASHBOARD_URL") or "https://jarvis-dashboard-amber.vercel.app").rstrip("/")
# 定時の見張り（scripts/jarvis_schedule_watch.py が30分おきに書く。⚫止まり・🔴失敗の数）
SCHEDULE_WATCH_JSON = Path(os.environ.get("REQUEST_DECK_SCHEDULE_WATCH") or REPO / ".jarvis_state" / "schedule_watch.json")
SCHEDULE_WATCH_STALE_H = 3  # これより古い見張りの結果は「古い」と添える
# キーを押した記録（プラグインの worker が書く。キーの ID と時刻だけ・題は書かない）
KEY_BOARD_SYNC_KEY = "kpi_key_board"  # 画面（KPI のキー盤）が読む sync_meta の鍵
PRESS_LOG = STATE_DIR / "press_log.jsonl"

# 時間帯（場面）。hours は [始め, 終わり) の時（JST・Mac の時計）。終わり < 始め は日をまたぐ。
#   tab＝下の区分タブの既定・status＝上に出す状態キーの順・macros＝上に出すまとめ押し。
#   どの場面でも「松野さんの番」のキーを先頭に出す（画面側）。
SCENES = [
    {"id": "morning", "label": "朝", "hours": [5, 10], "tab": "buy",
     "status": ["red_streak", "schedule_stopped", "owner_turn"], "macros": ["morning_round"]},
    {"id": "desk", "label": "机", "hours": [10, 18], "tab": "buy",
     "status": ["owner_turn", "schedule_stopped", "red_streak"], "macros": ["deal_round"]},
    {"id": "night", "label": "夜", "hours": [18, 5], "tab": "team",
     "status": ["owner_turn", "red_streak", "schedule_stopped"], "macros": ["night_round"]},
]

# まとめ押し: 1押しで画面を順に開く（開くだけ。読むだけの画面に限る）。
#   決まり: 承認・送信・削除・お金に関わる物は1押しにしない。下の語が名前・手順に入る物、
#   区分「お金」へ切り替える物は書き出さない（worker でも同じ確かめをする）。
MACROS = [
    {"id": "morning_round", "label": "朝の見回り", "note": "続く赤→定時の見張り→松野さんの番",
     "steps": [{"open": DASHBOARD + "/kpi/red"}, {"open": DASHBOARD + "/schedule-watch"}, {"tab": "buy"}]},
    {"id": "deal_round", "label": "物件の見回り", "note": "物件の一覧→物件探しのタブ",
     "steps": [{"open": DEALS_UI}, {"tab": "buy"}]},
    {"id": "night_round", "label": "夜の締め", "note": "KPI→AIチームのタブ",
     "steps": [{"open": DASHBOARD + "/kpi"}, {"tab": "team"}]},
]
MACRO_FORBIDDEN = ("承認", "送信", "送る", "削除", "消す", "振込", "振り込", "送金", "支払", "決済", "入金", "出金", "購入", "お金")
MACRO_FORBIDDEN_TABS = ("money",)
MACRO_MAX_STEPS = 4
# 押した記録からまとめ候補を出す: 10分以内に続けて押した2キーが、何日あったか
PRESS_PAIR_WINDOW_MS = 10 * 60 * 1000
PRESS_PAIR_MIN_DAYS = 3
PRESS_LOOKBACK_DAYS = 28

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


# ---------------------------------------------------------------- 4) 状態キー（アイテム519）


def read_schedule_watch(path: Path | None = None, now: datetime | None = None) -> dict[str, Any]:
    """止まっている定時の数（⚫止まり＋🔴失敗）。読めない時は value=None（0 と見せない）。"""
    p = path or SCHEDULE_WATCH_JSON
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        c = d.get("counts") or {}
        black, red = int(c.get("black") or 0), int(c.get("red") or 0)
    except (OSError, ValueError, TypeError, AttributeError) as e:
        return {"value": None, "error": type(e).__name__}
    out: dict[str, Any] = {"value": black + red, "detail": f"⚫{black} 🔴{red}"}
    try:
        at = datetime.fromisoformat(str(d.get("checked_at")))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        out["at_ms"] = int(at.timestamp() * 1000)
        age_h = ((now or datetime.now(timezone.utc)) - at).total_seconds() / 3600
        out["old"] = age_h > SCHEDULE_WATCH_STALE_H
    except (TypeError, ValueError):
        out["old"] = True
    return out


def read_red_streaks() -> dict[str, Any]:
    """続く赤（KPI）の数。Supabase sync_meta.red_streak_meta（GHA red-streaks が1日3回書く）の線越えの数。"""
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or ""
    if not url or not key:
        return {"value": None, "error": "NoKey"}
    req = urllib.request.Request(
        f"{url}/rest/v1/sync_meta?key=eq.red_streak_meta&select=value,updated_at",
        headers={"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as res:  # noqa: S310 (固定の https)
            rows = json.load(res)
        v = rows[0]["value"]
        v = json.loads(v) if isinstance(v, str) else v
        out: dict[str, Any] = {"value": int(v["over_line"]), "detail": f"今赤{int(v.get('open') or 0)}"}
        at = v.get("generated_at") or rows[0].get("updated_at")
        if at:
            out["at_ms"] = int(datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp() * 1000)
        return out
    except Exception as e:  # noqa: BLE001 読めなくても他のキーは出す
        return {"value": None, "error": type(e).__name__}


def status_tone(value: int | None, old: bool = False) -> str:
    """数が1以上なら赤（danger）、0なら緑、読めない・古い時は灰。"""
    if value is None or old:
        return "neutral"
    return "danger" if value > 0 else "success"


def build_status(keys: list[dict[str, Any]], owner_turn: int, schedule: dict[str, Any], red: dict[str, Any]) -> list[dict[str, Any]]:
    owner_items = sum(1 for k in keys if k["next"] == "owner" and not k.get("snoozed") and k["kind"] == "item")
    rows = [
        {"id": "owner_turn", "label": "松野さんの番", "value": owner_turn, "unit": "件",
         "detail": f"アイテム{owner_items}・物件{owner_turn - owner_items}", "tone": status_tone(owner_turn), "url": None},
        {"id": "schedule_stopped", "label": "止まった定時", "unit": "本", "url": DASHBOARD + "/schedule-watch", **schedule},
        {"id": "red_streak", "label": "続く赤", "unit": "件", "url": DASHBOARD + "/kpi/red", **red},
    ]
    for r in rows:
        r.setdefault("tone", status_tone(r.get("value"), bool(r.get("old"))))
        r["key"] = f"status:{r['id']}"
    return rows


# ---------------------------------------------------------------- 5) まとめ押し（アイテム519）


def macro_refused(macro: dict[str, Any]) -> str | None:
    """1押しにしてはいけない物なら理由。承認・送信・削除・お金の語、お金のタブ、多すぎる手順。"""
    text = " ".join(
        [str(macro.get("label") or ""), str(macro.get("note") or "")]
        + [str(s.get("open") or s.get("tab") or "") for s in macro.get("steps") or []]
    )
    hit = next((w for w in MACRO_FORBIDDEN if w in text), None)
    if hit:
        return f"「{hit}」を含む"
    steps = macro.get("steps") or []
    if not steps or len(steps) > MACRO_MAX_STEPS:
        return "手順の数が合わない"
    for s in steps:
        if set(s) - {"open", "tab"} or len(s) != 1:
            return "開く・タブ以外の手順"
        if s.get("tab") in MACRO_FORBIDDEN_TABS:
            return "お金のタブ"
    return None


def safe_macros(macros: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    out = []
    for m in macros if macros is not None else MACROS:
        why = macro_refused(m)
        if why:
            print(f"# まとめ押し {m.get('id')} は出さない: {why}", file=sys.stderr)
            continue
        out.append({**m, "key": f"macro:{m['id']}"})
    return out


def read_press_log(path: Path | None = None, now_ms: int | None = None) -> list[dict[str, Any]]:
    p = path or PRESS_LOG
    since = (now_ms or int(time.time() * 1000)) - PRESS_LOOKBACK_DAYS * 86400 * 1000
    out = []
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                if int(r["at"]) >= since and isinstance(r.get("key"), str):
                    out.append({"key": r["key"], "at": int(r["at"])})
            except (ValueError, KeyError, TypeError):
                continue
    except OSError:
        return []
    return sorted(out, key=lambda r: r["at"])


def macro_candidates(presses: list[dict[str, Any]], keys_by_id: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """押した記録から「続けて押す2キー」を数える。候補を出すだけで、まとめ押しには自動で足さない。
    お金の区分のキー・まとめ押し自身は候補にしない。"""
    days: dict[tuple[str, str], set[str]] = {}
    for a, b in zip(presses, presses[1:]):
        if a["key"] == b["key"] or b["at"] - a["at"] > PRESS_PAIR_WINDOW_MS:
            continue
        if any(k.startswith("macro:") for k in (a["key"], b["key"])):
            continue
        if any((keys_by_id.get(k) or {}).get("category") in MACRO_FORBIDDEN_TABS for k in (a["key"], b["key"])):
            continue
        day = datetime.fromtimestamp(a["at"] / 1000).date().isoformat()
        days.setdefault((a["key"], b["key"]), set()).add(day)
    out = [
        {"keys": list(pair), "days": len(d), "labels": [(keys_by_id.get(k) or {}).get("short") or k for k in pair]}
        for pair, d in days.items()
        if len(d) >= PRESS_PAIR_MIN_DAYS
    ]
    return sorted(out, key=lambda c: -c["days"])[:3]


# ---------------------------------------------------------------- 5) 画面（KPI のキー盤）へ写す


def key_board_payload(deck: dict[str, Any]) -> dict[str, Any] | None:
    """キー盤へ写す形。アイテムだけ・短い題だけ。アイテムが読めなかった回は None（写さない）。"""
    if not (deck.get("sources", {}).get("items") or {}).get("ok"):
        return None
    items = []
    seen: set[int] = set()
    for k in deck.get("keys", []):
        if k.get("kind") != "item" or k.get("number") in seen:
            continue
        seen.add(k["number"])
        items.append(
            {
                "n": k["number"],
                "t": k.get("short") or "",
                "s": k.get("status"),
                "c": k.get("bot_code"),
                "b": k.get("bot_id"),
                "at": k.get("updated_at") or 0,
                "z": bool(k.get("snoozed")),
            }
        )
    return {"version": 1, "generated_at": deck["generated_at"], "generated_at_ms": deck["generated_at_ms"], "items": items}


def push_key_board(payload: dict[str, Any]) -> bool:
    """sync_meta の1行を上書きする（新しい表は作らない）。値はログに出さない。"""
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or ""
    if not url or not key:
        print("# push skip: JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が無い", file=sys.stderr)
        return False
    body = json.dumps(
        [{"key": KEY_BOARD_SYNC_KEY, "value": json.dumps(payload, ensure_ascii=False), "updated_at": payload["generated_at"]}],
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/rest/v1/sync_meta?on_conflict=key",
        data=body,
        method="POST",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates,return=minimal",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30):  # noqa: S310 (固定の https)
            return True
    except Exception as e:  # noqa: BLE001 写せなくても deck.json は生かす
        print(f"# push skip: {type(e).__name__}", file=sys.stderr)
        return False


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
    status = build_status(keys, counts["owner_turn"], read_schedule_watch(), read_red_streaks())
    keys_by_id = {k["key"]: k for k in keys}
    presses = read_press_log()
    deck = {
        "version": 1,
        "generated_at": now_iso(),
        "generated_at_ms": int(time.time() * 1000),
        "categories": CATEGORIES,
        "sources": sources,
        "counts": counts,
        "keys": keys,
        "status": status,
        "scenes": SCENES,
        "macros": safe_macros(),
        "usage": {"presses": len(presses), "candidates": macro_candidates(presses, keys_by_id)},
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
    ap.add_argument("--push", action="store_true", help="アイテムの分だけを画面（KPI のキー盤）へ写す")
    args = ap.parse_args()
    deck, rc = build(args.no_deals)
    summary = {
        "at": deck["generated_at"],
        "sources": deck["sources"],
        "owner_turn": deck["counts"]["owner_turn"],
        "by_category": deck["counts"]["by_category"],
        "deal_stages": deal_stage_counts(deck["keys"]),
        "status": {r["id"]: r.get("value") for r in deck["status"]},
        "presses": deck["usage"]["presses"],
        "macro_candidates": len(deck["usage"]["candidates"]),
    }
    if not args.dry_run:
        try:
            write_atomic(DECK_PATH, deck)
        except OSError as e:
            print(f"# deck.json を書けない: {type(e).__name__}", file=sys.stderr)
            return 1
        summary["wrote"] = str(DECK_PATH)
    if args.push:
        board = key_board_payload(deck)
        if board is None:
            summary["push"] = "skip（アイテムが読めていない）"
        elif args.dry_run:
            summary["push"] = f"dry-run（{len(board['items'])}件）"
        else:
            summary["push"] = f"{len(board['items'])}件" if push_key_board(board) else "失敗"
    print(json.dumps(summary, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
