#!/usr/bin/env python3
"""チャットの発言が「お礼・了承だけ」「ファイルだけ」かを、AI なしで見分ける（116 の赤の判定ずれ）。

迷ったら False（＝要返信のまま残す）。質問・依頼・予定の相談・数字・知らせが少しでも混じれば
「お礼・了承だけ」とは見なさない。

使う所: jarvis_night_triage.find_unreplied_chat（候補を作る時）／jarvis_mail_ops_signal（赤を数える時）
メールの返信は is_mail_ack_only（引用と署名を外してから同じ見分け。赤を数える時だけ使う）
"""
from __future__ import annotations

import re
import unicodedata

# LINE の書き出し行: "2026/10/28 20:12  山田太郎  本文"（名前と本文の間は空白2つ以上）
_SPEAKER_RE = re.compile(r"^\s*\d{4}/\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2}\s+(.+?)\s{2,}(\S.*)$")
_MARKUP_RE = re.compile(r"</?details>|<summary>.*?</summary>|<!--.*?-->", re.I | re.S)
_ATTACH_LINE_RE = re.compile(r"^\s*\*\*添付ファイル\*\*\s*[:：].*$", re.M)
_SAVED_RE = re.compile(r"[（(]受信添付\s*[:：][^\n]*[）)]")
_MEDIA_RE = re.compile(r"\[(?:画像|写真|スタンプ|動画|ファイル|ボイスメッセージ|アルバム)\]")
# 本文がファイル名1つだけの行（Chatwork の添付）
_FILENAME_LINE_RE = re.compile(
    r"^\s*[^\n。!?！？]{1,120}\.(?:pdf|docx?|xls[xm]?|pptx?|csv|txt|srt|zip|jpe?g|png|gif|heic|mp[34]|mov|m4a|wav)\s*$",
    re.I | re.M,
)
# 宛名だけの行・宛名の印
_TO_RE = re.compile(r"\[(?:To:\d+|rp\s[^\]]*|返信[^\]]*)\]|^\s*(?:CC|TO)\s*[:：]", re.I | re.M)
_AT_RE = re.compile(r"^\s*@\S+\s*", re.M)
_NAME_LINE_RE = re.compile(r"^[^\n。!?！？、]{1,24}(?:さん|様|さま)\s*$", re.M)

# お礼・了承そのもの。言い切りだけ（「助かります」は「〜いただけると助かります」の依頼があるので入れない）
_ACK = (
    r"(?:承知|了解|かしこまり|畏まり|(?:分|判|わ)かり)(?:(?:いた|致)?しま|まし|で|ま)?(?:した|す)?"
    r"|りょうかい(?:です)?"
    r"|(?:ありがとう|有難う|有り難う)(?:(?:ござい|御座い)(?:ます|ました))?"
    r"|感謝(?:いたします|致します|します|です)|助かりました"
    r"|大丈夫(?:です|でした)?|問題(?:ない|なかった)です|問題(?:ありません|ございません)(?:でした)?"
    r"|ok(?:です)?|オッケー(?:です)?"
)
_TAIL = r"(?:よ|ね|よね|w+|笑)?"
_ACK_ONLY_RE = re.compile(rf"(?:{_ACK}){_TAIL}", re.I)
# 「〜の件、」「〜なので」のような短い前置きが付いた了承
_ACK_END_RE = re.compile(rf".{{1,30}}?(?:{_ACK}){_TAIL}", re.I)
# それだけでは了承と見なさないが、混じっていてよいあいさつ・受けた側の一言
_COURTESY_RE = re.compile(
    r"(?:はい|こちらこそ|お疲れ(?:様|さま)(?:です|でした)|(?:いつも)?(?:大変)?お世話になっ(?:ております|ています|てます)"
    r"|(?:引き続き|今後とも|どうぞ|何卒)*(?:よろしく|宜しく)(?:お願い(?:(?:いた|致)?します)?)?"
    r"|(?:では|早速)?(?:やってみます|試してみます|(?:対応|確認)(?:いた|致)?します))" + _TAIL
)
# 1つでもあれば要返信のまま（質問・依頼・予定の相談・知らせ）
_NEEDS_REPLY_RE = re.compile(
    r"\?|\d|https?:|(?:です|ます|ません|でしょう|ました|ない|の)か(?:ね|な)?(?:$|[。!、,\s])"
    r"|お願い|下さい|ください|いただけ|頂け|いただきたい|頂きたい|もらえ|ほしい|欲しい|希望|お手数|至急|急ぎ"
    r"|教えて|いかが|どう(?:し|で|なり|思)|どちら|どれ|どこ|いつ(?!も)|なぜ|何時|何日|何曜"
    r"|日程|日時|予定|都合|来週|今週|再来週|明日|明後日|本日中|今日中|月末|曜日|打ち?合わせ|面談|訪問|内見"
    r"|ただし|ただ、|しかし|けど|けれど|ですが|ますが|ましたが|ちなみに|なお|一方|まだ|できません|出来ません|ダメ|NG",
    re.I,
)

# 相手の質問・依頼。「よろしくお願いします」だけのあいさつは数えない
_CLOSING_RE = re.compile(
    r"(?:^|(?<=[。!、\s]))(?:引き続き|今後とも|どうぞ|何卒|以上)*[、\s]*(?:よろしく|宜しく)お願い[^\s。!?]*"
    r"|(?:お大事に|お気をつけて|ご自愛)[^\s。!?]*(?:ください|下さい)"
)
_ASK_RE = re.compile(
    r"\?|(?:です|ます|ません|でしょう|ました)か(?:ね)?(?:$|[。!、,\s])|お願い|下さい|ください|いただけ|頂け"
    r"|いただきたい|頂きたい|もらえ|ほしい|欲しい|教えて|いかが|至急|ご都合",
    re.M,
)


def message_text(body: str, self_re: re.Pattern[str] | None = None) -> tuple[str, bool]:
    """(発言の文, ファイル等が付いていたか)。書き出しの飾り・日時・発言者・添付の印を外す。

    1つの本文に複数人の発言が入っている時は、自分（self_re）の最後の発言より後だけを見る。
    """
    raw = _MARKUP_RE.sub("\n", str(body or ""))
    lines: list[str] = []
    media = False
    for line in raw.splitlines():
        m = _SPEAKER_RE.match(line)
        if m and self_re is not None and self_re.search(m.group(1)):
            lines, media = [], False
            continue
        line = m.group(2) if m else line
        if re.fullmatch(r"\s*-{3,}\s*", line):
            continue
        for pat in (_ATTACH_LINE_RE, _SAVED_RE, _MEDIA_RE, _FILENAME_LINE_RE):
            line, n = pat.subn("", line)
            media = media or n > 0
        lines.append(line)
    return "\n".join(lines).strip(), media


def is_file_only(body: str, self_re: re.Pattern[str] | None = None) -> bool:
    """ファイル・画像だけで、文が1つも無い。"""
    text, media = message_text(body, self_re)
    return media and not text


def is_ack_only(body: str, self_re: re.Pattern[str] | None = None) -> bool:
    """お礼・了承だけ（質問・依頼・予定の相談・知らせが混じらない）。"""
    text, _media = message_text(body, self_re)
    for pat in (_TO_RE, _AT_RE, _NAME_LINE_RE):
        text = pat.sub("", text)
    text = unicodedata.normalize("NFKC", text)
    if not text.strip() or len(text) > 200:
        return False
    # 絵文字・記号は文の切れ目として扱う
    text = "".join(
        "。" if unicodedata.category(ch) in ("So", "Sk") else ("" if unicodedata.category(ch) in ("Cf", "Mn") else ch)
        for ch in text
    )
    acked = False
    for sentence in re.split(r"[。!\n~〜…]+", text):
        sentence = sentence.strip(" \t、,.・ー")
        if not sentence:
            continue
        parts = [re.sub(r"\s+", "", p) for p in re.split(r"[、,]", sentence)]
        parts = [p for p in parts if p and not _COURTESY_RE.fullmatch(p)]
        if not parts:
            continue
        rest = "、".join(parts)
        if _NEEDS_REPLY_RE.search(rest):
            return False
        if not (all(_ACK_ONLY_RE.fullmatch(p) for p in parts) or _ACK_END_RE.fullmatch(rest)):
            return False
        acked = True
    return acked


def has_ask(body: str, self_re: re.Pattern[str] | None = None) -> bool:
    """質問か依頼が入っている。お礼・ファイルの前の発言へ戻るかどうかの判断に使う。"""
    text = unicodedata.normalize("NFKC", message_text(body, self_re)[0])
    return bool(_ASK_RE.search(_CLOSING_RE.sub("", text)))


# ---- メールの返信（引用と署名を外してから見る・2026-12-31 アイテム589） ----
_QUOTE_START_RE = re.compile(
    r"^\s*(?:-{2,}\s*(?:Original Message|元のメッセージ|転送メッセージ|Forwarded message)\s*-{2,}.*"
    r"|>.*|(?:From|差出人)\s*[:：].*|On\s.+wrote:|\d{4}[年/-]\d{1,2}[月/-]\d{1,2}.*[:：<>])\s*$",
    re.I | re.M,
)
_QUOTE_HEADER_RE = re.compile(r"^[>\s]*(?:From|Sent|To|Cc|Date|Subject|差出人|送信日時|宛先|件名)\s*[:：].*$", re.I | re.M)
_SLOT_RE = re.compile(r"(\d{1,2})/(\d{1,2})(?:\s*\([月火水木金土日]\))?の?\s*(\d{1,2}):(\d{2})")
_MAIL_GREETING_RE = re.compile(r"^\s*お世話になります[。\s]*$", re.M)
# こちらの依頼をそのまま受けた一言（「この内容で募集させていただきます」など）。1文まるごとの時だけ
_MAIL_ACCEPT_RE = re.compile(
    r"(?:^|(?<=[。!]))[^\S\n]*(?:引き続き|(?:この|こちらの|上記の|(?:頂|いただ)いた)内容(?:で|にて)|、)+"
    r"募集(?:を(?:継続|開始))?(?:させて(?:頂き|いただき)|いたし|致し|し)ます(?=[。!]|\s*$)",
    re.M,
)
# 罫線で始まる署名（■ ■ ■ や ----- の直後の数行に連絡先がある物だけ）
_RULE_LINE_RE = re.compile(r"^\s*(?:[■□◆◇●○★☆*=\-_─━―~+#]\s*){5,}$", re.M)
_CONTACT_RE = re.compile(r"〒|\b(?:TEL|FAX|MAIL|E-?MAIL)\b|電話", re.I)
_QUESTION_RE = re.compile(r"\?|(?:です|ます|ません|でしょう|ました)か|教えて|追伸")
_SIGNATURE_MAX_LINES = 4
_SIGNATURE_LINE_MAX = 30


def _normalize_slots(text: str) -> str:
    """日時の書き方をそろえる（12月28日（月）の11時30分 → 12/28(月)の11:30）。"""
    t = unicodedata.normalize("NFKC", text)
    t = re.sub(r"(\d{1,2})月\s*(\d{1,2})日", r"\1/\2", t)
    t = re.sub(r"(\d{1,2})時\s*(\d{1,2})分", r"\1:\2", t)
    return re.sub(r"(\d{1,2})時(?!間)", r"\1:00", t)


def _slots(text: str) -> set[tuple[int, ...]]:
    return {tuple(int(x) for x in m.groups()) for m in _SLOT_RE.finditer(text)}


def _cut_ruled_signature(text: str) -> str:
    """罫線で始まり連絡先が続く署名を外す。署名より後に質問があれば外さない（＝要対応のまま）。"""
    for m in _RULE_LINE_RE.finditer(text):
        after = text[m.end():]
        near = [ln for ln in after.splitlines() if ln.strip()][:4]
        if _CONTACT_RE.search("\n".join(near)):
            return text if _QUESTION_RE.search(after) else text[: m.start()]
    return text


def is_mail_ack_only(body: str) -> bool:
    """メールの返信が、お礼・了承だけ。迷ったら False（要対応のまま）。

    - 引用（元のメール）より前だけを見る。引用の無いメールは、何への了承か分からないので False。
      ただし「この内容で募集させていただきます」のように、受けた中身を自分で書いている時は引用が無くてもよい。
    - 末尾の署名は、短い行が数行だけの時と、罫線で始まり連絡先が続く時に外す。ほかの電話・URL・文が混じる署名は
      外さない（＝False になる）。
    - 日時は、こちらが引用の中で書いた日時と同じ時だけ了承の復唱とみなす。違う日時は予定の相談として残す。
    """
    raw = str(body or "").replace("\r\n", "\n")
    m = _QUOTE_START_RE.search(raw)
    head = _cut_ruled_signature(_normalize_slots(raw[: m.start()] if m else raw))
    if not m and not _MAIL_ACCEPT_RE.search(head):
        return False
    offered = _slots(_normalize_slots(_QUOTE_HEADER_RE.sub("", raw[m.start():]))) if m else set()
    head = _SLOT_RE.sub(lambda x: "" if tuple(int(v) for v in x.groups()) in offered else x.group(0), head)
    lines = [ln.strip() for ln in head.splitlines() if ln.strip()]
    # 「…ます。引き続きよろしく」のように文の続きで終わる行は、署名ではなく文として見る
    lines = [ln + "。" if re.search(r"[。!].*[^。!]$", ln) else ln for ln in lines]
    ends = [i for i, ln in enumerate(lines) if re.search(r"[。!]$", ln)]
    if not ends:
        return False
    sign = lines[ends[-1] + 1:]
    if len(sign) > _SIGNATURE_MAX_LINES or any(
        len(ln) > _SIGNATURE_LINE_MAX or _NEEDS_REPLY_RE.search(ln) or re.search(r"[。、]|です|ます", ln) for ln in sign
    ):
        return False
    text = _MAIL_GREETING_RE.sub("", "\n".join(lines[: ends[-1] + 1]))
    return is_ack_only(_MAIL_ACCEPT_RE.sub("承知しました", text))


# ---- 運営事務局の回答（こちらの質問への助言。読むだけ・2027-01-01） ----
_OFFICE_FIRST_LINE_RE = re.compile(r"^(?:神・?大家さん倶楽部\s*)?運営事務局です[。\s]*$")
# 毎回付く「※ お願い ※」の定型。ここから下は見ない
_OFFICE_FOOTER_RE = re.compile(r"^\s*-{3,}\s*※\s*お願い\s*※\s*-{3,}\s*$", re.M)
# 助言の文（「〜しましょう」「〜と思います」）には当てず、こちらへの逆質問・依頼・日程の相談だけに当てる
_OFFICE_ASK_RE = re.compile(
    r"か(?:ね|な)?\s*(?:[。!]|$)|候補日|日程|日時|(?:\d|今|明)日(?:中|まで)|来週|今週"
    r"|送って|送付し|送り|提出|返信|返答|ご回答|ご連絡|知らせて|(?:資料|情報).{0,6}(?:必要|ありません|見られません)",
    re.M,
)


def is_office_answer_only(body: str) -> bool:
    """運営事務局が、こちらの質問へ「＞質問 →回答」の形で助言を返しただけのメール。迷ったら False。

    逆質問・依頼・日程の相談が混じる物は要対応のまま残す。引用（＞）の行はこちらの文なので見ない。
    """
    text = unicodedata.normalize("NFKC", str(body or "").replace("\r\n", "\n"))
    foot = _OFFICE_FOOTER_RE.search(text)
    lines = [ln.strip() for ln in (text[: foot.start()] if foot else text).splitlines() if ln.strip()]
    if not lines or not _OFFICE_FIRST_LINE_RE.match(lines[0]):
        return False
    rest = lines[1:]
    first_answer = next((i for i, ln in enumerate(rest) if re.match(r"[→⇒➡]", ln)), None)
    if first_answer is None or not any(ln.startswith(">") for ln in rest[:first_answer]):
        return False
    own = "\n".join(ln for ln in rest if not ln.startswith(">"))
    return not (_ASK_RE.search(own) or _OFFICE_ASK_RE.search(own))
