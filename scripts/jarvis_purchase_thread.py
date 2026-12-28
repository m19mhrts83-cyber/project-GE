#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""物件購入: どの物件の話かを見分け、物件ごとに1本のスレッドを守る台帳（アイテム740・2026-12-29）。

1物件＝1スレッド。ここは見分け・席取り・伏せ・試し見（preview）だけで、Slack には投稿しない。
投稿する係は後の段でここを呼ぶ。今 DB に書く関数を呼ぶ所は無く、SLACK_CHANNEL_PURCHASE が空なら書こうとしても止まる。

同じ物件とみなす順（この4つで1つに決まった時だけ、自動でそのスレッドへ）:
  1. メールのスレッド  2. duplicate_of  3. 掲載 URL  4. 番地まで同じ住所＋同じ値段
業者＋値段＋地名、町名だけ、2つ以上に当たる時は「候補」。人が選ぶまで物件のスレッドには出さない（kind=vendor）。

覚える所（非公開の DB の sync_meta。表は足さない）:
  purchase_thread:<代表の案件 id>   … 物件のスレッド
  purchase_thread:v:<業者の鍵>      … 物件が決まる前の「業者：○○社」のスレッド
  purchase_msg:<Message-ID の要約>:<スレッドの鍵> … 同じメールを同じスレッドへ2回出さない
席は新規追加だけで取る（key が主キーなので、同時に動いても取れるのは1つ）。

  python scripts/jarvis_purchase_thread.py preview --days 30   # 件数だけ。DB にも Slack にも書かない

標準出力には物件名・会社名・差出人・件名・本文・住所を出さない（件数だけ）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path
from typing import Any, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jarvis_kurashift_re_deal_dedupe_merge import (  # noqa: E402
    deal_listing_url,
    inquiry_progress_rank,
    normalize_listing_url,
    price_key,
)

CHANNEL_ENV = "SLACK_CHANNEL_PURCHASE"
THREAD_PREFIX = "purchase_thread:"
MSG_PREFIX = "purchase_msg:"
STUCK_AFTER = timedelta(minutes=15)
DEAL_ACTIVE_KEY = "slack_deal_active"  # 113 が案件に残すスレッドの記録
MAX_CANDIDATES = 5


def channel() -> str:
    return (os.environ.get(CHANNEL_ENV) or "").strip()


def _dict(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _sj(deal: dict[str, Any]) -> dict[str, Any]:
    return _dict(deal.get("summary_json"))


# ---------- 物件の鍵 ----------

_KANJI_DIGIT = {c: str(i) for i, c in enumerate("〇一二三四五六七八九")}
_CHOME = re.compile(r"([一二三四五六七八九十]{1,3})(?=丁目)")
_PREFS = (
    "北海道|東京都|大阪府|京都府|(?:青森|岩手|宮城|秋田|山形|福島|茨城|栃木|群馬|埼玉|千葉|神奈川|新潟|富山|石川|福井|山梨|長野|"
    "岐阜|静岡|愛知|三重|滋賀|兵庫|奈良|和歌山|鳥取|島根|岡山|広島|山口|徳島|香川|愛媛|高知|福岡|佐賀|長崎|熊本|大分|宮崎|鹿児島|沖縄)県"
)
_PREF = re.compile(_PREFS)
# 郡は書いたり書かなかったりする。郡上市・大和郡山市のような市の名前は落とさない
_GUN = re.compile(r"^[一-龥]{1,4}郡(?=[^市]*?[町村])")
_JP = "一-龥々ぁ-んァ-ヶー"
_ADDRESS = re.compile(
    rf"(?P<place>[{_JP}]{{1,8}}[市区郡町村][{_JP}]*?)"
    r"(?P<num>\d+(?:(?:丁目|番地の?|番町?|号|の|-)\d+)+|\d+番地?)(?!\d|,\d{3}|\.\d|[万億円㎡年%])(?P<tail>.*)"
)
_TOWN = re.compile(rf"[{_JP}]{{1,6}}?(?:[市区村][{_JP}]{{1,8}}?町|郡[{_JP}]{{1,6}}?町|[市区村][{_JP}]{{2,10}}(?=\d))")


def _kanji_number(s: str) -> str:
    if "十" not in s:
        return "".join(_KANJI_DIGIT[c] for c in s)
    a, b = s.split("十", 1)
    return str(int(_KANJI_DIGIT.get(a, "1")) * 10 + int(_KANJI_DIGIT.get(b, "0")))


def _split_pref(s: str) -> tuple[str, str]:
    """(都道府県, その後ろ)。左から順に当てる（「東京都府中市」を京都府と読まない）。"""
    hits = list(_PREF.finditer(s))
    return (hits[-1].group(), s[hits[-1].end():]) if hits else ("", s)


def _flat(text: Any) -> str:
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = re.sub(r"(?<=\d)[‐‑‒–—―−ー](?=\d)", "-", s)
    s = re.sub(r"(?<=\d)[ \t]+(?=\d)", "|", s)  # 「134-2 740万」を1つの数字にしない
    s = re.sub(r"[ \t]+", "", s)
    return _CHOME.sub(lambda m: _kanji_number(m.group(1)), s)


def address_key(text: Any) -> str:
    """番地まで書かれた住所の鍵「県/市町名番地」。県が書かれていない時は「市町名番地」だけ。

    丁目まで・番地なし・かっこの中だけの番地は ""（別の物件を巻き込まない）。
    """
    s = _flat(text).split("(", 1)[0]
    s = re.sub(r"^\[[^\]]*\]", "", re.sub(r"^[^:]{0,12}:", "", s))
    m = _ADDRESS.search(s)
    if not m:
        return ""
    nums = re.findall(r"\d+", m.group("num"))
    if len(nums) == 1 and "番" not in m.group("num"):
        return ""
    place = re.sub(r"大字|字", "", _GUN.sub("", _split_pref(m.group("place"))[1]))
    room = re.search(r"(\d+)号室", m.group("tail"))
    pref = _split_pref(s[: m.end("place")])[0]
    return f"{pref + '/' if pref else ''}{place}{'-'.join(nums)}{'#' + room.group(1) if room else ''}"


def split_address(key: str) -> tuple[str, str]:
    """住所の鍵 → (県か "", 市町名から後ろ)"""
    pref, sep, rest = key.partition("/")
    return (pref, rest) if sep else ("", key)


def address_keys_in(text: Any) -> set[str]:
    return {k for k in (address_key(line) for line in str(text or "").splitlines()) if k}


def town_key(text: Any) -> str:
    """市区町村＋町名まで。候補を挙げるためだけに使う。"""
    s = re.sub(r"^\[[^\]]*\]", "", _flat(text))
    m = _TOWN.search(_split_pref(s)[1])
    return _GUN.sub("", m.group(0)) if m else ""


def deal_location(deal: dict[str, Any]) -> str:
    sj = _sj(deal)
    return str(sj.get("address") or _dict(sj.get("grok")).get("location") or "")


def url_key(raw: Any) -> str:
    """掲載ページの鍵。会社のトップページ（道が無い URL）は物件の手がかりにしない。"""
    if not re.match(r"https?://", str(raw or "").strip()):
        return ""
    key = normalize_listing_url(str(raw))
    _, _, path = key.partition("/")
    return key if path else ""


def deal_address(deal: dict[str, Any]) -> tuple[str, str]:
    """(県か "", 「市町名番地|値段」)。番地か値段が無ければ ("", "")。"""
    pref, rest = split_address(address_key(deal_location(deal)) or address_key(deal.get("title")))
    price = price_key(deal.get("price_man"))
    return (pref, f"{rest}|{price}") if rest and price else ("", "")


# ---------- 物件ごとにまとめる ----------

@dataclass
class Properties:
    """案件の行を物件ごとにまとめた物。root は組の印で、代表の案件とは別。"""

    deals: dict[str, dict[str, Any]]
    root: dict[str, str]
    members: dict[str, list[str]]
    by_url: dict[str, str]
    # 「市町名番地|値段」→ 県（書かれていなければ ""）→ 物件
    by_address: dict[str, dict[str, set[str]]]

    def at_address(self, address: str, price: str) -> str:
        """住所と値段が同じ物件。県まで見て1つに決まる時だけ返す。"""
        pref, rest = split_address(address)
        prefs = self.by_address.get(f"{rest}|{price}", {}) if price else {}
        if pref and pref in prefs:
            hits = prefs[pref]
        elif pref and any(prefs):
            return ""  # 同じ市町名・番地で、県が違う
        else:
            hits = set().union(*prefs.values())
        return next(iter(hits)) if len(hits) == 1 else ""

    def group_of(self, deal_id: str) -> list[str]:
        return self.members.get(self.root.get(deal_id, ""), [])

    def representative(self, root: str) -> str:
        """代表の案件。今スレッドがある行 → 問合せが進んだ行 → 生きている行 → 早く来た行の順。"""

        def order(did: str) -> tuple[Any, ...]:
            d = self.deals[did]
            active = _dict(_sj(d).get(DEAL_ACTIVE_KEY))
            has_thread = bool(active.get("ts")) and active.get("state") != "closed"
            dead = str(d.get("status") or "") in ("archived", "passed")
            return (not has_thread, dead, -inquiry_progress_rank(d), str(d.get("first_seen_at") or "9"), did)

        return min(self.members[root], key=order)


def group_deals(deals: Iterable[dict[str, Any]]) -> Properties:
    by_id = {str(d["id"]): d for d in deals if d.get("id")}
    parent = {i: i for i in by_id}

    def find(i: str) -> str:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    urls: dict[str, str] = {}
    places: dict[str, dict[str, list[str]]] = {}
    for did, d in by_id.items():
        dup = str(_sj(d).get("duplicate_of") or "")
        if dup in by_id:
            join(did, dup)
        url = url_key(deal_listing_url(d))
        if url:
            join(did, urls.setdefault(url, did))
        pref, place = deal_address(d)
        if place:
            places.setdefault(place, {}).setdefault(pref, []).append(did)
    for prefs in places.values():
        # 県が書かれていない行は、当てはまる県が1つの時だけ寄せる。2つ以上なら、どの県か決めつけない
        same = [ids for p, ids in prefs.items() if p]
        if len(same) <= 1:
            same = [[i for ids in prefs.values() for i in ids]]
        for ids in same:
            for i in ids[1:]:
                join(ids[0], i)
    root = {i: find(i) for i in by_id}
    members: dict[str, list[str]] = {}
    for i, r in root.items():
        members.setdefault(r, []).append(i)
    return Properties(
        by_id, root, members, {k: root[i] for k, i in urls.items()},
        {k: {p: {root[i] for i in ids} for p, ids in prefs.items()} for k, prefs in places.items()},
    )


# ---------- 1通の行き先 ----------

@dataclass(frozen=True)
class Mail:
    subject: str = ""
    body: str = ""
    from_email: str = ""
    gmail_thread_id: str = ""
    message_id: str = ""
    vendor_id: str = ""
    price_man: float | None = None
    area: str = ""
    received_at: str = ""


@dataclass(frozen=True)
class Route:
    """kind: property＝1つの物件 / split＝物件ごとに分ける / vendor＝業者のスレッド（候補があれば添える）"""

    kind: str
    how: str
    roots: tuple[str, ...] = ()
    candidates: tuple[str, ...] = ()


_URL = re.compile(r"https?://[^\s<>\"'）)」】]+")


def _candidates(mail: Mail, props: Properties, outbound: dict[str, set[str]]) -> tuple[str, ...]:
    from jarvis_kurashift_re_sibling_deals import find_reply_link

    row = {
        "title": mail.subject, "price_man": mail.price_man, "area": mail.area, "first_seen_at": mail.received_at,
        "summary_json": {"from": mail.from_email},
    }
    found: list[str] = []
    linked, _ = find_reply_link(row, props.deals.values(), outbound=outbound)
    if linked:
        found.append(props.root[linked])
    text = _flat(f"{mail.subject}\n{mail.body}")
    for did, d in props.deals.items():
        # 問合せをした生きている物件だけ。町名だけで当てるので、広げると関係ない候補が並ぶ
        if str(d.get("status") or "") in ("archived", "passed") or not inquiry_progress_rank(d):
            continue
        town = town_key(deal_location(d)) or town_key(d.get("title"))
        if town and town in text:
            found.append(props.root[did])
    return tuple(dict.fromkeys(found))[:MAX_CANDIDATES]


def route_mail(
    mail: Mail,
    props: Properties,
    threads: dict[str, set[str]],
    outbound: dict[str, set[str]] | None = None,
) -> Route:
    """threads: 案件 id → メールのスレッド。outbound: 案件 id → 問合せを送った宛先のドメイン。"""
    text_hits: dict[str, str] = {}
    for u in _URL.findall(f"{mail.subject}\n{mail.body}"):
        k = url_key(u)
        if k in props.by_url:
            text_hits.setdefault(props.by_url[k], "listing_url")
    price = price_key(mail.price_man)
    for a in address_keys_in(f"{mail.subject}\n{mail.body}"):
        hit = props.at_address(a, price)
        if hit:
            text_hits.setdefault(hit, "address_price")

    tid = mail.gmail_thread_id
    by_thread = {props.root[d] for d, ts in threads.items() if tid and tid in ts and d in props.root}
    if len(text_hits) > 1:
        return Route("split", "many", tuple(sorted(text_hits)))
    if len(by_thread) == 1:
        root = next(iter(by_thread))
        if text_hits and root not in text_hits:
            # 前の物件のスレッドに、別の物件の紹介が来た。どちらの話かは決めつけない
            return Route("vendor", "thread_vs_text", (), tuple(sorted({root, *text_hits})))
        return Route("property", "thread", (root,))
    if len(by_thread) > 1:
        return Route("vendor", "ambiguous_thread", (), tuple(sorted(by_thread))[:MAX_CANDIDATES])
    if text_hits:
        root, how = next(iter(text_hits.items()))
        return Route("property", how, (root,))
    found = _candidates(mail, props, outbound or {})
    return Route("vendor", "candidates" if found else "unknown", (), found)


def vendor_key(mail: Mail) -> str:
    """業者のスレッドの鍵。台帳の id → 会社のドメイン → アドレス（フリーメール）。"""
    from jarvis_mail_action_mgmt import SHARED_DOMAINS

    if mail.vendor_id:
        return f"v:id:{mail.vendor_id}"
    addr = parseaddr(mail.from_email)[1].strip().lower()
    if "@" not in addr:
        return ""
    dom = addr.rsplit("@", 1)[1]
    return f"v:addr:{addr}" if dom in SHARED_DOMAINS else f"v:domain:{dom}"


def message_key(message_id: str, thread_key: str) -> str:
    """同じメール × 同じスレッドの鍵。admin と estate の両方に届いた写しも Message-ID は同じ。無い時は ""。"""
    mid = re.sub(r"\s+", "", message_id or "").strip("<>")
    return f"{MSG_PREFIX}{hashlib.sha256(mid.encode()).hexdigest()[:32]}:{thread_key}" if mid else ""


# ---------- 席（sync_meta） ----------

class WritesOff(RuntimeError):
    """SLACK_CHANNEL_PURCHASE が空の間は書かない。"""


@dataclass(frozen=True)
class Seat:
    key: str
    value: dict[str, Any] = field(default_factory=dict)
    at: str = ""

    @property
    def thread_key(self) -> str:
        return self.key[len(THREAD_PREFIX):]

    @property
    def posted(self) -> bool:
        return self.value.get("state") == "posted" and bool(self.value.get("ts"))

    def covers(self, ids: set[str]) -> bool:
        return self.value.get("state") != "yielded" and bool(ids & {self.thread_key, *self.value.get("aliases", [])})


def _is_duplicate_key(e: Exception) -> bool:
    return str(getattr(e, "code", "")) == "23505" or "23505" in str(e)


def _insert(sb: Any, key: str, value: dict[str, Any]) -> bool:
    """新規追加できたら True、既にあれば False。updated_at は DB の時計に任せる（席の早い順に使う）。"""
    if not channel():
        raise WritesOff(CHANNEL_ENV)
    try:
        sb.table("sync_meta").insert({"key": key, "value": json.dumps(value, ensure_ascii=False)}).execute()
        return True
    except Exception as e:
        if _is_duplicate_key(e):
            return False
        raise


def _update(sb: Any, key: str, value: dict[str, Any]) -> None:
    if not channel():
        raise WritesOff(CHANNEL_ENV)
    sb.table("sync_meta").update({"value": json.dumps(value, ensure_ascii=False)}).eq("key", key).execute()


def load_seats(sb: Any) -> list[Seat]:
    out: list[Seat] = []
    while True:
        rows = (
            sb.table("sync_meta").select("key,value,updated_at").like("key", f"{THREAD_PREFIX}%").order("key")
            .range(len(out), len(out) + 999).execute().data or []
        )
        out.extend(Seat(str(r["key"]), _dict(json.loads(r.get("value") or "{}")), str(r.get("updated_at") or "")) for r in rows)
        if len(rows) < 1000:
            return out


@dataclass(frozen=True)
class Claim:
    """status: mine＝親を立ててよい / existing＝そのスレッドへ返信 / busy＝ほかの係が立てている途中 / conflict＝人が選ぶ"""

    status: str
    seat: Seat | None = None


def _pick(seats: list[Seat]) -> Claim | None:
    posted = [s for s in seats if s.posted]
    if len(posted) > 1:
        return Claim("conflict")
    if posted:
        return Claim("existing", posted[0])
    return Claim("busy", min(seats, key=lambda s: (s.at, s.key))) if seats else None


def claim_thread(sb: Any, thread_key: str, aliases: Iterable[str] = ()) -> Claim:
    """親を立てる前に席を取る。別の代表 id で取られた席も、別名が重なれば同じ物件とみなす。"""
    ids = {thread_key, *aliases}
    prior = _pick([s for s in load_seats(sb) if s.covers(ids)])
    if prior:
        return prior
    key = f"{THREAD_PREFIX}{thread_key}"
    value = {"state": "posting", "aliases": sorted(ids - {thread_key})}
    if not _insert(sb, key, value):
        return Claim("busy")
    # 同時に別の代表 id で席を取った係がいないか、取った後にもう一度見る。譲るのは後から取った方
    seats = [s for s in load_seats(sb) if s.covers(ids)]
    mine = next((s for s in seats if s.key == key), None)
    others = [s for s in seats if s.key != key]
    if mine is None:
        return Claim("busy")
    if any(s.posted or (s.at, s.key) < (mine.at, mine.key) for s in others):
        _update(sb, key, {**value, "state": "yielded"})
        return _pick(others) or Claim("busy")
    return Claim("mine", mine)


def mark_posted(sb: Any, seat: Seat, *, channel_id: str, ts: str) -> None:
    _update(sb, seat.key, {**seat.value, "state": "posted", "channel": channel_id, "ts": ts})


def claim_message(sb: Any, message_id: str, thread_key: str) -> bool:
    """このメールをこのスレッドへ出してよければ True。Message-ID が無い時は出さない（呼ぶ側が人へ回す）。"""
    key = message_key(message_id, thread_key)
    return bool(key) and _insert(sb, key, {"state": "claimed"})


def stuck_seats(seats: Iterable[Seat], now: datetime) -> list[Seat]:
    """席だけあって親が無いまま時間が過ぎた物。二重になるので自動では立て直さず、人に知らせる。"""
    out = []
    for s in seats:
        if s.value.get("state") != "posting":
            continue
        try:
            at = datetime.fromisoformat(s.at.replace("Z", "+00:00"))
        except ValueError:
            out.append(s)
            continue
        if now - (at if at.tzinfo else at.replace(tzinfo=timezone.utc)) > STUCK_AFTER:
            out.append(s)
    return out


# ---------- 鍵の番号を伏せる ----------

MASK_KEY = "【伏せ：鍵の番号】"
HIDDEN_TEXT = "鍵の案内あり・Gmail で見る"
_KEY_WORD = re.compile(
    r"鍵|カギ|かぎ(?![らりるれろっ])|暗唱番号|パスコード|キー\s*(?:ボックス|BOX)|key\s*box|暗証|(?<!フリー)ダイ[ヤア]ル|解錠|開錠|施錠"
    r"|オートロック(?!完備|付|有|あり|つき)|スマートロック|ロック番号", re.I)
_PHONE = r"(?<!\d)0\d{1,4}[-(]\d{1,4}[-)]\d{3,4}(?!\d)|(?<!\d)0\d{9,10}(?!\d)"
# 鍵の番号に見えない数字（日時・値段・広さ・階・部屋・所要時間）
_PHONE_ONLY = re.compile(_PHONE)
_UNIT = (
    r"(?:\d{4}|\d{1,2})年|\d{1,2}(?:月|日|時|分|階|丁目|%|LDK|DK|K)|\d{1,4}(?:号室|番地)|\d[\d,.]*(?:円|万|億|㎡|m2|坪)"
    r"|\d{1,2}:\d{2}(?!\d)|(?:20\d{2}/)?\d{1,2}/\d{1,2}(?![\d/])"
)
# 電話番号・時刻・日付は、鍵の番号と見分けがつかない書き方がある
_PHONE_BEFORE = re.compile(r"(?:電話|携帯|TEL|FAX|℡|連絡先)[^\d]{0,12}$", re.I)
_CODE_BEFORE = re.compile(rf"(?:{_KEY_WORD.pattern}|番号|コード|No\.?)\s*(?:は|が|[:：])?\s*$", re.I)
_LOOKS_LIKE_CODE = re.compile(r"\d{1,2}:\d{2}|\d{1,2}/\d{1,2}")
_KEEP_OR_DIGITS = re.compile(
    rf"(?P<keep>{_PHONE}|{_UNIT})|(?P<url>https?://[^\s<>\"']+)"
    r"|(?P<num>[A-Za-z]?\d(?:[\s\-→>,、.・*#]*\d)*[A-Za-z*#]?)"
)
_N = "〇零一二三四五六七八九十百千壱弐参拾"
_KANA_N = "ゼロ|ぜろ|レイ|れい|イチ|いち|ニ|に|サン|さん|ヨン|よん|シ|し|ゴ|ご|ロク|ろく|ナナ|なな|シチ|しち|ハチ|はち|キュウ|きゅう|ク|く"
# 漢数字の並び・丸数字・読みがな。1文字の漢数字は「〜は五です」「右に三、」のような言い切りの時だけ
_SPELLED = re.compile(
    rf"[{_N}][\s・、,\-→]*[{_N}]|[①-⑳]|(?:は|が|に|へ|[:：])\s*[{_N}]\s*(?:です|番|と|[、。・,.)）]|$)"
    rf"|(?:(?:{_KANA_N})[\s・、,\-→]*){{4,}}"
)
_LETTERS = re.compile(r"[A-Za-z]+")
# 鍵の番号ではない英字。ここに無い英字が鍵の言葉の近くにあれば、本文ごと出さない
_PLAIN_LETTERS = frozenset(
    "key box keybox ok pdf fax tel mail email line url hp re fw fwd cc no am pm".split()
)
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
_AFTER_LINES = 3


@dataclass(frozen=True)
class SafeText:
    text: str
    hidden: bool = False
    masked: int = 0


def mask_key_numbers(text: str) -> SafeText:
    """鍵の言葉がある行と、その前1行・後ろ3行（空行は数えない）の数字を伏せる。

    番号の扱いは決まっていない（2026-12-29）ので、伏せすぎる側に倒す。
    漢数字や英字で書かれていて伏せきれない恐れがある時は、本文ごと出さない。
    電話番号は「電話」「TEL」などの言葉が直前にある時だけ残す。
    """
    lines = str(text or "").splitlines()
    flat = [unicodedata.normalize("NFKC", x) for x in lines]
    filled = [i for i, x in enumerate(flat) if x.strip()]
    near: set[int] = set()
    for pos, i in enumerate(filled):
        if _KEY_WORD.search(flat[i]):
            near.update(filled[max(0, pos - 1): pos + _AFTER_LINES + 1])
    if not near:
        return SafeText(str(text or ""))
    if any(_SPELLED.search(lines[i]) or _SPELLED.search(flat[i]) for i in near):
        return SafeText(HIDDEN_TEXT, hidden=True)
    masked = 0

    def hide(m: re.Match[str]) -> str:
        nonlocal masked
        keep, before = m.group("keep"), m.string[: m.start()]
        if keep and (_PHONE_BEFORE.search(before) if _PHONE_ONLY.fullmatch(keep)
                     else not (_LOOKS_LIKE_CODE.fullmatch(keep) and _CODE_BEFORE.search(before))):
            return keep
        masked += 1
        return MASK_KEY

    for i in near:
        new = _KEEP_OR_DIGITS.sub(hide, flat[i])
        left = _LETTERS.findall(_KEEP_OR_DIGITS.sub(" ", _EMAIL.sub(" ", flat[i])))
        if any(w.lower() not in _PLAIN_LETTERS for w in left):
            return SafeText(HIDDEN_TEXT, hidden=True)
        if new != flat[i]:
            lines[i] = new
    return SafeText("\n".join(lines), masked=masked)


def safe_text(text: str) -> SafeText:
    """#物件購入 に載せる前に通す。パスワード・口座・カード番号は #管理会社 と同じ関数で伏せる。"""
    from jarvis_mail_action_mgmt import mask_account_numbers
    from jarvis_mail_full_text import redact_credentials

    keys = mask_key_numbers(str(text or ""))
    if keys.hidden:
        return keys
    return SafeText(mask_account_numbers(redact_credentials(keys.text)), masked=keys.masked)


# ---------- 試し見（書かない） ----------

def mail_from_triage(row: dict[str, Any]) -> Mail:
    from jarvis_kurashift_property_mail_match import CITY_HINTS, parse_price_man

    pl = _dict(row.get("payload"))
    subject, body = str(row.get("subject") or ""), str(row.get("original_body") or "")
    text = f"{subject}\n{body}"
    return Mail(
        subject=subject,
        body=body,
        from_email=str(row.get("from_email") or ""),
        gmail_thread_id=str(row.get("gmail_thread_id") or ""),
        message_id=str(pl.get("message_id_header") or ""),
        vendor_id=str(pl.get("vendor_id") or ""),
        price_man=parse_price_man(text),
        area=next((c for c in CITY_HINTS if c in text and c not in ("愛知", "岐阜県", "三重")), ""),
        received_at=str(row.get("created_at") or ""),
    )


def _pages(make: Any, cursor: str = "id", size: int = 1000) -> list[dict[str, Any]]:
    """id の続きから読む（行が多く、範囲指定で後ろまで読むと時間切れになるため）。"""
    out: list[dict[str, Any]] = []
    while True:
        q = make().order(cursor).limit(size)
        if out:
            q = q.gt(cursor, out[-1][cursor])
        rows = q.execute().data or []
        out.extend(rows)
        if len(rows) < size:
            return out


DEAL_COLS = (
    "id,title,area,price_man,status,source,inquiry_status,inquiry_thread_id,inquiry_sent_at,"
    "property_fingerprint,first_seen_at,summary_json"
)


def preview(sb: Any, *, days: int, now: datetime | None = None) -> dict[str, Any]:
    from jarvis_kurashift_re_sibling_deals import deal_threads, outbound_hosts_by_deal, threads_by_deal

    now = now or datetime.now(timezone.utc)
    deals = _pages(lambda: sb.table("kurashift_re_deals").select(DEAL_COLS))
    messages = _pages(
        lambda: sb.table("kurashift_re_deal_messages").select("id,deal_id,direction,to_email,thread_id")
    )
    since = (now - timedelta(days=days)).isoformat()
    rows = _pages(
        lambda: sb.table("triage_items")
        .select("id,subject,original_body,from_email,gmail_thread_id,payload,created_at")
        .like("id", "re-vendor-%").gte("created_at", since)
    )
    seats = load_seats(sb)
    props = group_deals(deals)
    recorded = threads_by_deal(messages)
    threads = {i: deal_threads(d, recorded) for i, d in props.deals.items()}
    outbound = outbound_hosts_by_deal(messages)

    kinds: Counter[str] = Counter()
    hows: Counter[str] = Counter()
    keys: Counter[str] = Counter()
    masks: Counter[str] = Counter()
    no_destination = no_message_id = 0
    for row in rows:
        mail = mail_from_triage(row)
        r = route_mail(mail, props, threads, outbound)
        kinds[r.kind] += 1
        hows[r.how] += 1
        targets = [props.representative(x) for x in r.roots] or [vendor_key(mail)]
        no_destination += not all(targets)
        no_message_id += not mail.message_id
        for t in targets:
            k = message_key(mail.message_id, t)
            if k:
                keys[k] += 1
        safe = safe_text(f"{mail.subject}\n{mail.body}")
        masks["hidden" if safe.hidden else "masked" if safe.masked else "as_is"] += 1

    live = {
        props.root[i] for i, d in props.deals.items()
        if str(d.get("status") or "") not in ("archived", "passed") and inquiry_progress_rank(d)
    }
    return {
        "ok": True,
        "writes": False,
        "mails": len(rows),
        "kind": dict(kinds),
        "how": dict(hows),
        "key_numbers": dict(masks),
        "no_destination": no_destination,
        "no_message_id": no_message_id,
        "same_mail_again": sum(n - 1 for n in keys.values()),
        "deals": len(deals),
        "properties": len(props.members),
        "inquired_properties": len(live),
        "seats": len(seats),
        "stuck_seats": len(stuck_seats(seats, now)),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="物件購入のスレッドの見分け（試し見だけ・書かない）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preview", help="業者の返信を過去の分に当て、出し先の件数だけを出す")
    p.add_argument("--days", type=int, default=30)
    args = ap.parse_args()
    from jarvis_kurashift_re_deal_dedupe_merge import sb_client

    print(json.dumps(preview(sb_client(), days=args.days), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
