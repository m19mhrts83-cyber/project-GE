#!/usr/bin/env python3
"""物件紹介メールの取込で「物件ではない」と言い切れるメールを見分ける（AI なし・2026-12-10 松野さん決定）。

使う所:
  - scripts/jarvis_kurashift_property_mail_match.py … 取込時に新しい物件の行にしない
  - scripts/jarvis_property_research_117.py … 117 の候補から、取込済みのそれらを外す

見分ける型（迷う型は外さない）:
  - own_handoff_copy: KURASHIFT の問合せ依頼の控え
  - no_listing_reply: 紹介なしの返信で、引用を除く本文に物件の要素がないもの
  - own_inquiry_copy: 物件を探す問合せの明示的な送信控え
  - own_form_receipt: 問合せへの受付・自動返信（物件資料の送付返信は残す）
  - vendor_directory: 修繕などの業者一覧・まとめ（物件の要素があれば残す）

紹介フォーム由来は is_intro=True なら必ず ""。
受付判定は114の事前確認・再問合せ止めとも共用する。

受付控えの見落とし対策（2026-12-27）: is_form_receipt は言い回しの幅を広げた版（「〜をいただき誠に
ありがとうございます」「お問合せ内容のご確認」「自動配信メール」など）。受付控え＝会社の Web フォームから
もう問合せた証拠なので、114 の問合せ候補・保留リマインド・511 の催促から外すのに使う。
環境変数 JARVIS_RECEIPT_GUARD_DISABLE=1 で広げた判定ごと止まり、元の動きに戻る。
"""
from __future__ import annotations

import os
import html
import re
import unicodedata

# config/kurashift_re_inquiry_auto.yaml の grok_handoff.subject_prefix・jarvis_kurashift_re_inquiry_channel と同じ印
HANDOFF_SUBJECT_MARK = "[KURASHIFT問合せ依頼]"
HANDOFF_BODY_MARK = "KURASHIFT からの物件第一問合せ依頼です"

# 「紹介できる物件がない」の言い回し（空白・改行を除いてから当てる）。
# 「条件に合う物件がございましたら」のような仮定・依頼の形は当たらないようにしている
_NO_LISTING_PATTERNS = (
    r"紹介(が|は)(難し|困難)",
    r"紹介(すること)?(が|は)?(でき|出来)(かね|ない|ません)",
    r"紹介できる物件(は|が)(ござい|あり)ません",
    r"紹介できる物件(は|が)(ない|無い)",
    r"(条件|希望)に(合う|合致する|沿う|かなう)物件(は|が)(ござい|あり)ません",
    r"(条件|希望)に(合う|合致する|沿う|かなう)物件(は|が)(見つかりません|ない状況|無い状況)",
    r"該当(する)?物件(は|が)(ござい|あり)ません",
)

# 物件の要素（1つでもあれば物件の可能性があるので外さない）。会社の署名の住所で外れないよう、
# 住所そのものは数えない（「所在地」の見出しは数える）
_LISTING_HINTS = (
    r"\d[\d,，]*\s*万\s*円",
    r"\d[\d,，]*\s*(億|万)\s*\d*\s*円?\s*(で|の)?\s*(売|販売)",
    r"(表面|想定)?利回り\s*[：:]?\s*\d",
    r"\d+(\.\d+)?\s*(㎡|m2|m²|坪)",
    r"築\s*\d+\s*年",
    r"[1-9]\s*[SLDK]{2,4}",
    r"所在地",
    r"(土地|建物|延床|敷地)面積",
)

# 返信の引用部分の始まり（ここから下は相手の本文ではない）
_QUOTE_START = re.compile(
    r"^\s*(-{2,}.*(Original|元のメッセージ|転送).*|.*wrote:\s*$|\d{4}年\d{1,2}月\d{1,2}日.*[:：]\s*$|From:\s.*|差出人:\s.*)",
    re.IGNORECASE,
)


def strip_quoted(text: str) -> str:
    """返信の引用（> の行と、引用の見出しから下）を除く。"""
    out: list[str] = []
    for line in (text or "").splitlines():
        if _QUOTE_START.match(line):
            break
        if line.lstrip().startswith((">", "＞")):
            continue
        out.append(line)
    return "\n".join(out)


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def is_own_handoff_copy(subject: str, text: str = "") -> bool:
    return HANDOFF_SUBJECT_MARK in (subject or "") or _squash(HANDOFF_BODY_MARK) in _squash(text)


def has_listing_hint(text: str) -> bool:
    return any(re.search(p, text or "") for p in _LISTING_HINTS)


def is_no_listing_reply(subject: str, text: str) -> bool:
    own = strip_quoted(text)
    flat = _squash(own)
    if not any(re.search(p, flat) for p in _NO_LISTING_PATTERNS):
        return False
    return not has_listing_hint(f"{subject}\n{own}")


# 問合せフォームの自動返信（受付控え）。件名か冒頭に受付のお礼があり、本文に「送った内容の写し」の印がある
_RECEIPT_THANKS = re.compile(
    r"お問い?合わ?せ(頂き|いただき|を)?(誠に)?(ありがとうござい|を?受け?付け|を承り)"
    r"|ご?送信(頂き|いただき)?(誠に)?ありがとうござい"
)
_RECEIPT_ECHO = re.compile(
    r"ご?送信内容の?(確認|控え)|ご?入力内容|以下の内容で(受け?付け|送信)|受付番号|お問い?合わ?せ内容\s*[\]】:：]"
)


def is_own_form_receipt(subject: str, text: str = "") -> bool:
    """自分が送った問合せフォームの受付控え（自動返信）か。物件の紹介メールではない。"""
    head = _squash(f"{subject}\n{(text or '')[:400]}")
    if not _RECEIPT_THANKS.search(head):
        return False
    return bool(_RECEIPT_ECHO.search(text or "")) or bool(_RECEIPT_ECHO.search(subject or ""))


RECEIPT_GUARD_DISABLE_ENV = "JARVIS_RECEIPT_GUARD_DISABLE"

_ACK = re.compile(
    r"(問い?合わ?せ|ご?送信|リクエスト|資料請求|申し?込み?).{0,14}(ありがとう|有難う|有り難う|受け?付け|承り)"
    r"|(問い?合わ?せ|リクエスト|送信|申し?込み?)内容の?ご?確認"
)
# 機械が返した印、または送った内容の写しの印（どちらも無ければ人の返信かもしれないので外さない）
_AUTO_OR_ECHO = re.compile(
    r"自動(返信|配信|送信|応答)|自動(で|的に)(送|返信|配信)|システムから送信"
    r"|(以下|下記)の?(お?問い?合わ?せ)?内容(で|にて|を).{0,8}(受け?付け|送信|承)"
    r"|(送信|登録|入力|お?問い?合わ?せ)(を?(いただい|頂い|頂きまし|いただきまし)た)?ご?内容(は|の|を|に)?.{0,3}"
    r"(以下|下記|ご?確認|控え|受け?付け)"
    r"|お名前.{0,20}(フリガナ|ふりがな|電話番号|メールアドレス)"
    r"|受付番号|問い?合わ?せ番号|お?問い?合わ?せ(情報|内容)([\]】:：》＞>＝=\-ー─━]|$)"
)
# 相手が物件や資料を出している返信（受付控えではない）
_REPLY_WITH_MATERIAL = re.compile(
    r"資料.{0,8}(お送り(いた|致|しま|させ)|送付(いた|致|しま|させ))|下記の?物件は?いかが|添付(いた|致|しま|の(資料|ファイル))"
)


def receipt_guard_on() -> bool:
    return (os.environ.get(RECEIPT_GUARD_DISABLE_ENV) or "").strip().lower() not in ("1", "true", "yes", "on")


def is_form_receipt(subject: str, text: str = "") -> bool:
    """受付控えか（広い版）。止めている時は元の is_own_form_receipt と同じ。"""
    if not receipt_guard_on():
        return is_own_form_receipt(subject, text)
    own = strip_quoted(text)
    if is_own_form_receipt(subject, own):
        return True
    plain = re.sub(r"(?is)<(style|script)\b.*?</\1>|<!--.*?-->|<[^>]+>", " ", own)
    head = _squash(f"{subject}\n{plain[:600]}")
    if not _ACK.search(head) or _REPLY_WITH_MATERIAL.search(head):
        return False
    return bool(_AUTO_OR_ECHO.search(head))


# 件名または冒頭に控えの明示があり、本文が「物件を探す」依頼であるものだけ。
_INQUIRY_COPY = re.compile(
    r"(問い?合わ?せ|送信)(内容)?の?(控え|写し|コピー)"
    r"|(送信済み|送信した)(メール|問い?合わ?せ)"
)
_SEARCH_REQUEST = re.compile(
    r"(戸建て?|一戸建て?|物件).{0,30}(探して(い|おり)|探す|探しております)"
    r"|(戸建て?|一戸建て?|物件).{0,30}(紹介|ご案内).{0,15}(ください|下さい|お願い|いただけ)"
)
_VENDOR_DIRECTORY = re.compile(
    r"(修繕|修理|リフォーム|工事|施工|管理|仲介)?業者(の)?(一覧|リスト|まとめ|候補)"
    r"|(修繕|修理|リフォーム|工事|施工)(会社|業者)の?(一覧|リスト|まとめ|候補)"
)


_FORM_FORWARD = re.compile(r"ホームページ.{0,30}(問い?合わ?せ).{0,20}より(メールがありました|送信)")
_DIGEST_TITLE = re.compile(r"[(（]\s*(\d+)\s*件\s*[)）]")


def is_multi_listing_digest(title: str, text: str = "") -> bool:
    """2件以上の物件をまとめた通知。単一物件として取り込まない。"""
    t = unicodedata.normalize("NFKC", title or "")
    m = _DIGEST_TITLE.search(t)
    if m and int(m.group(1)) >= 2 and re.search(r"物件|新着|値下げ", t):
        return True
    plain = html.unescape(re.sub(r"<[^>]+>", " ", strip_quoted(text)))
    flat = _squash(plain)
    # 件数のない定期配信。登録条件に基づく旨の明記があるものだけ。
    if "本メールはマッチングメールです" in flat and "ご希望条件" in flat:
        return True
    # 配信条件の説明より前に具体的な物件があるメールは残す。
    marker = "【物件情報の配信について】"
    if marker in plain and "配信条件を変更" in flat:
        return not has_listing_hint(plain.split(marker, 1)[0])
    return False


def is_own_inquiry_copy(subject: str, text: str) -> bool:
    own = strip_quoted(text)
    head = _squash(f"{subject}\n{own[:300]}")
    # お礼や「控え」の語がないフォーム入力の通知。希望欄と連絡先欄を両方要求。
    form_fields = (re.search(r"[\[【]希望(種別|地域)[\]】]", own)
                   and re.search(r"[\[【](お名前|連絡方法)[\]】]", own)
                   and re.search(r"[\[【]質問事項[\]】]", own))
    return bool((_INQUIRY_COPY.search(head) or _FORM_FORWARD.search(head) or form_fields)
                and _SEARCH_REQUEST.search(_squash(own))
                and not _REPLY_WITH_MATERIAL.search(_squash(own)))


def is_vendor_directory(subject: str, text: str) -> bool:
    own = strip_quoted(text)
    # 本文中の付記だけで物件紹介を落とさない。題名が業者一覧のものに限定。
    return bool((_VENDOR_DIRECTORY.search(_squash(subject))
                 or "[Grok修繕候補]" in (subject or ""))
                and not has_listing_hint(f"{subject}\n{own}"))


def not_listing_reason(subject: str, text: str, *, is_intro: bool = False) -> str:
    """物件ではないと言い切れる時だけ理由を返す。言い切れない時は ""（取り込む・候補に残す）。"""
    if is_intro:
        return ""
    if is_own_handoff_copy(subject, text):
        return "own_handoff_copy"
    own = strip_quoted(text)
    if is_own_inquiry_copy(subject, own):
        return "own_inquiry_copy"
    if (not _REPLY_WITH_MATERIAL.search(_squash(own))
            and is_form_receipt(subject, own)):
        return "own_form_receipt"
    if is_vendor_directory(subject, own):
        return "vendor_directory"
    if is_multi_listing_digest(subject, own):
        return "multi_listing_digest"
    if is_no_listing_reply(subject, text):
        return "no_listing_reply"
    return ""
