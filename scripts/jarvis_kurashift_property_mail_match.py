#!/usr/bin/env python3
"""物件紹介メール → kurashift_re_deals 候補（メールの送信なし・dry-run 既定）。

何をする物か:
  Gmail の admin（主）と estate（補完）から物件紹介メールを、estate から [Grok調査] メールを読み、
  点数を付けて「候補（viewing／info）」と「明らかに対象外（passed）」に分け、KURASHIFT の案件にする。AI は呼ばない。

振り分け（二重経路可）:
  - 物件紹介・購入シグナル → 本スクリプト（KURASHIFT 評価）。**パートナー差出も含む**
  - パートナー差出は Jarvis「パートナー」レーンにも残る（管理軸）。排他ではない
  - その他の要確認／要約 → Jarvis ダッシュボード general
  - 自分たちの問合せ依頼の控え・「紹介できる物件はない」返信は行を作らない（jarvis_kurashift_mail_not_listing.py）

使い方（リポの checkout で。Google API と supabase の入った Python を使う）:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_property_mail_match.py --check      # 設定と token の確認
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_property_mail_match.py --dry-run    # 読むだけ
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_property_mail_match.py --apply      # ★本番の取込
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_property_mail_match.py --grok-only --apply  # [Grok調査] だけ
  # 単件の手動既読（確認／対象外ジョブからも呼ばれる）
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_property_mail_match.py \\
    --mark-read-deal-id <uuid>

  --days／--limit  何日前まで／1つの箱から何通まで読むか（既定 120／40。--limit は 50 まで）

dry-run と apply の違い（取込）:
  --dry-run  Gmail と買い進め基準（Supabase）を読み、件数と上位の題名を出すだけ。案件の書き込みも既読付けもしない。
             どちらも付けない時も同じ。本文の計測リンクは行き先を調べるために開く（apply と同じ）
  --apply    案件を追加し、取り込めたメールを既読にする（取込＝見た印。候補も対象外も）。受付終了の見送り・
             内見への繰り上げ・取込後の掃除（jarvis_kurashift_re_cleanup）・Obsidian の同期も続けて行う
  ★取込では、両方付けると --apply が勝つ。

取込以外（どれか1つ。取込はしない）:
  --mark-read-all-imported    既存の未既読を一括既読。--apply で反映（--dry-run も付けると反映しない）
  --backfill-interest-forms   紹介フォームの URL を既存の行へ埋める。同上
  --mark-read-deal-id <uuid>  ★何も付けなくても既読にする。試す時は --dry-run
  --pass-uketsuke-existing    ★何も付けなくても見送りにする。試す時は --dry-run（--apply と両方なら反映する）

設定（値はリポに書かない。名前の一覧は config/personal.example.env）:
  JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY
      必須（dry-run でも基準を読む）。環境変数だけを見る。無ければ、足りない名前を出して終了コード 1 で止まる
  次は任意で、環境変数 → .env.jarvis_private の順に読む（jarvis_personal_config.py）:
  KURASHIFT_MAIL_TOKEN_DIR  Gmail の token の置き場（既定 このリポの 215 のマニュアルフォルダ）
  CONTACT_LIST_PATH         パートナーの連絡先一覧（YAML）。無ければホームの OneDrive の従来の場所 →
                            リポの写し（連絡先一覧.snapshot.yaml）。どれも無ければパートナーの印が付かないだけ
  自分のアドレスの見分け（問合せ依頼の控えを除く）は jarvis_kurashift_re_inquiry_channel.py の設定に従う。
  地域の語・点数の線・除外する件名は、このファイルの定数（CITY_HINTS・CANDIDATE_SCORE_MIN など）。

秘密の読み方:
  Gmail の token は token_livingsupport.json（admin）と token_estate.json（estate）。公開リポに入れない。
  期限切れならその場で更新して使う（ファイルへは書き戻さない）。鍵・token の値は表示しない。
  標準出力には物件メールの題名が出るので、公開の場所に貼らない。

画面（ブラウザ）:
  使わない。Gmail API と Supabase だけなので、launchd・SSH・GitHub Actions・画面ロック中でも動く（selenium_env は
  共用の Python 環境の名前で、Selenium は使わず、--headless の指定も要らない）。token の再認可だけは本人の画面での
  同意が要り、このスクリプトはしない（案内: jarvis_gmail_token_health.py）。

終了コード:
  0 最後まで動いた（片方の箱だけ読めない時も「FAIL」の行を出して続ける）／
  1 Supabase の設定が無い・例外・--check で不足あり・既読などの失敗／
  2 読む箱の token がどれも無い（何も書かずに止まる）・引数の誤り
  結果は標準出力の「KURASHIFT_RESULT:」の行に JSON で出る。

呼び出し元: 朝の Mac 更新・launchd/kurashift_grok_mail_noon_runner.sh・GHA（kurashift-re-daily-inquiry／
  kurashift-grok-mail-noon）・jarvis_kurashift_job_worker.py
テスト: scripts/tests/test_jarvis_kurashift_property_mail_match.py ほか test_kurashift_*mail*（ネット・本物の token なし）

使用アカウント: admin（主） + estate（補完） / Gmail API
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
from datetime import datetime, timezone
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_kurashift_mail_not_listing import HANDOFF_SUBJECT_MARK, not_listing_reason  # noqa: E402
from jarvis_kurashift_re_inquiry_channel import is_self_email  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya" / "C1_cursor" / "1b_Cursorマニュアル"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]

SUPABASE_ENVS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
TOKEN_DIR_ENV = "KURASHIFT_MAIL_TOKEN_DIR"
CONTACT_ENV = "CONTACT_LIST_PATH"

# パートナー判定用（メタ付与。取込除外には使わない）。CONTACT_LIST_PATH が無い時の既定
CONTACT_YAML = (
    Path.home()
    / "Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部"
    / "C2_ルーティン作業/26_パートナー社への相談/000_共通/連絡先一覧.yaml"
)
CONTACT_CI = (
    REPO
    / "215_kamiooya/C1_cursor/1b_Cursorマニュアル/連絡先一覧.snapshot.yaml"
)

# 広めに拾い、criteria でスコア
GMAIL_QUERY = (
    "(物件 OR 戸建 OR 戸建て OR 収益物件 OR 利回り OR 土地値 OR 不動産投資 OR 紹介)"
    " newer_than:{days}d -unsubscribe"
)

# 候補として残す最低点（未満は取込時に対象外＋既読）
CANDIDATE_SCORE_MIN = 2.0
# 戸建+エリア程度で内見（詳細取り寄せ〜日程調整）へ
VIEWING_SCORE_MIN = 5.0

SUBJECT_NOISE = (
    "号外",
    "ダイジェスト",
    "税理士",
    "平均年収",
    "夕方メール",
    "ワンルーム投資やめとけ",
    "成果報告",
    "[Grok部長]",
    "[Grok開発]",
    "日報",
    "探索追報",
)

CITY_HINTS = [
    "岡崎",
    "碧南",
    "知多",
    "安城",
    "豊田",
    "瀬戸",
    "春日井",
    "犬山",
    "一宮",
    "各務原",
    "岐阜",
    "大垣",
    "桑名",
    "四日市",
    "津市",
    "鈴鹿",
    "愛知",
    "岐阜県",
    "三重",
    "名古屋",
]

TOKEN_BY_SOURCE = {
    "mail_admin": "token_livingsupport.json",
    "mail_estate": "token_estate.json",
    "mail_grok": "token_estate.json",
}

# 同一配信が admin↔estate に二重着信するときの双子箱
TWIN_SOURCE = {
    "mail_admin": "mail_estate",
    "mail_estate": "mail_admin",
}

GROK_QUERY = 'subject:"[Grok調査]" newer_than:{days}d'
GROK_SUBJECT_PREFIX = "[Grok調査]"
# Grok 部長の日報・夕方・週次。物件ではないので取込の入口で外す（アイテム668）
GROK_REPORT_MARK = "[Grok部長]"

# 神大家物件紹介 → 末尾フォーム（運営相談・登録・配信停止は除外）
FORM_OS7_RE = re.compile(
    r"https?://form\.os7\.biz/f/([a-z0-9]+)/?", re.IGNORECASE
)
TRACKING_CLICK_RE = re.compile(
    r"https?://mail\.(?:omc7|os7)\.(?:com|biz)/l/[A-Za-z0-9/_-]+/?",
    re.IGNORECASE,
)
KAMIOOYA_INTRO_SUBJECT_RE = re.compile(r"【神大家】\s*物件紹介")
KAMIOOYA_INTRO_FROM_HINTS = (
    "kami.ooyasan-club@",
    "神・大家さん倶楽部事務局",
)
# 登録・運営相談・懇親会等（第一問合せフォームではない）
EXCLUDED_INTEREST_FORM_IDS = frozenset(
    {
        "82ccce37",  # 物件紹介メール登録
        "1906a1a5",  # 戸建て購入・運営相談（返信後レーン）
        "598d05a5",  # 請求書提出
    }
)


def resolve_click_redirect(url: str, *, timeout: float = 8.0) -> str | None:
    """mail.omc7 / mail.os7 クリック計測 URL を辿り form.os7 を得る。"""
    import urllib.error
    import urllib.request

    current = (url or "").strip()
    if not current:
        return None
    for _ in range(6):
        req = urllib.request.Request(
            current,
            method="HEAD",
            headers={"User-Agent": "JarvisKURASHIFT/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                final = resp.geturl() or current
                m = FORM_OS7_RE.search(final)
                if m and m.group(1).lower() not in EXCLUDED_INTEREST_FORM_IDS:
                    return f"https://form.os7.biz/f/{m.group(1).lower()}/"
                if final == current:
                    break
                current = final
        except Exception:
            # HEAD 拒否時は GET（本文は読まない）
            try:
                req2 = urllib.request.Request(
                    current,
                    method="GET",
                    headers={"User-Agent": "JarvisKURASHIFT/1.0"},
                )
                with urllib.request.urlopen(req2, timeout=timeout) as resp:
                    final = resp.geturl() or current
                    m = FORM_OS7_RE.search(final)
                    if m and m.group(1).lower() not in EXCLUDED_INTEREST_FORM_IDS:
                        return f"https://form.os7.biz/f/{m.group(1).lower()}/"
                    break
            except (urllib.error.URLError, Exception):
                break
    return None


def extract_interest_form(text: str) -> dict[str, Any]:
    """本文から神大家紹介の興味フォーム URL を抽出。"""
    raw = text or ""
    for m in FORM_OS7_RE.finditer(raw):
        fid = m.group(1).lower()
        if fid in EXCLUDED_INTEREST_FORM_IDS:
            continue
        return {
            "interest_form_url": f"https://form.os7.biz/f/{fid}/",
            "interest_form_id": fid,
            "interest_form_raw": m.group(0),
        }
    for m in TRACKING_CLICK_RE.finditer(raw):
        track = m.group(0)
        resolved = resolve_click_redirect(track)
        if resolved:
            fid_m = FORM_OS7_RE.search(resolved)
            fid = fid_m.group(1).lower() if fid_m else ""
            return {
                "interest_form_url": resolved,
                "interest_form_id": fid,
                "interest_form_raw": track,
            }
        return {
            "interest_form_url": track,
            "interest_form_id": "",
            "interest_form_raw": track,
        }
    return {}


def is_kamiooya_intro_mail(*, subject: str, from_hdr: str, text: str = "") -> bool:
    if KAMIOOYA_INTRO_SUBJECT_RE.search(subject or ""):
        return True
    fl = (from_hdr or "").lower()
    if any(h.lower() in fl for h in KAMIOOYA_INTRO_FROM_HINTS) and (
        extract_interest_form(text) or "物件紹介" in (subject or "")
    ):
        return True
    return False


def apply_kamiooya_intro_fields(
    sj: dict[str, Any],
    *,
    subject: str,
    from_hdr: str,
    text: str,
) -> dict[str, Any]:
    if not is_kamiooya_intro_mail(subject=subject, from_hdr=from_hdr, text=text):
        return sj
    sj["kamiooya_intro"] = True
    form = extract_interest_form(text)
    if form.get("interest_form_url"):
        sj["interest_form_url"] = form["interest_form_url"]
        if form.get("interest_form_id"):
            sj["interest_form_id"] = form["interest_form_id"]
        if form.get("interest_form_raw"):
            sj["interest_form_raw"] = form["interest_form_raw"]
    return sj


def _header_map_from_message(msg: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in (msg.get("payload") or {}).get("headers") or []:
        name = str(h.get("name") or "").lower()
        if name:
            out[name] = str(h.get("value") or "")
    return out


def find_twin_gmail_id(
    primary_source: str,
    gmail_id: str,
    *,
    subject: str | None = None,
    from_hdr: str | None = None,
) -> dict[str, Any] | None:
    """admin↔estate の同一 Message-ID（だめなら件名+From）を探す。"""
    twin_source = TWIN_SOURCE.get(str(primary_source))
    if not twin_source:
        return None
    twin_token = TOKEN_BY_SOURCE.get(twin_source)
    primary_token = TOKEN_BY_SOURCE.get(str(primary_source))
    if not twin_token or not primary_token:
        return None
    try:
        primary_svc = gmail_service(primary_token)
        msg = (
            primary_svc.users()
            .messages()
            .get(
                userId="me",
                id=str(gmail_id),
                format="metadata",
                metadataHeaders=["Message-ID", "Subject", "From"],
            )
            .execute()
        )
        hm = _header_map_from_message(msg)
        mid = (hm.get("message-id") or "").strip()
        subj = subject or hm.get("subject") or ""
        frm = from_hdr or hm.get("from") or ""
        twin_svc = gmail_service(twin_token)
        queries: list[str] = []
        if mid:
            bare = mid.strip("<>").strip()
            if bare:
                queries.append(f"rfc822msgid:{bare}")
        _, from_email = parseaddr(frm)
        from_email = (from_email or "").strip()
        if subj and from_email:
            safe_subj = subj.replace('"', "")[:120]
            queries.append(f'subject:"{safe_subj}" from:{from_email} newer_than:60d')
        for q in queries:
            res = (
                twin_svc.users()
                .messages()
                .list(userId="me", q=q, maxResults=3)
                .execute()
            )
            for m in res.get("messages") or []:
                tid = str(m.get("id") or "")
                if tid and tid != str(gmail_id):
                    return {
                        "source": twin_source,
                        "gmail_id": tid,
                        "query": q,
                    }
    except Exception as e:
        print(f"# twin lookup FAIL {primary_source}/{gmail_id}: {type(e).__name__}: {e}")
    return None


def mark_gmail_and_twin_read(
    source: str,
    gmail_id: str,
    *,
    subject: str | None = None,
    from_hdr: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """主箱＋双子箱を既読。"""
    primary = mark_gmail_message_read(source, gmail_id, dry_run=dry_run)
    out: dict[str, Any] = {"primary": primary, "twin": None}
    if not primary.get("ok"):
        return out
    if str(source) not in TWIN_SOURCE:
        return out
    twin = find_twin_gmail_id(
        source, gmail_id, subject=subject, from_hdr=from_hdr
    )
    if not twin:
        out["twin"] = {"ok": True, "skipped": "no_twin"}
        return out
    twin_mark = mark_gmail_message_read(
        twin["source"], twin["gmail_id"], dry_run=dry_run
    )
    out["twin"] = {**twin_mark, **twin}
    return out


def _field_after_label(text: str, label: str) -> str:
    """Markdown 行 `- ラベル: 値` から値を取る。"""
    pat = rf"^\s*[-*]\s*{re.escape(label)}\s*[:：]\s*(.+)$"
    for line in text.splitlines():
        m = re.match(pat, line.strip())
        if m:
            return m.group(1).strip()
    return ""


def _section_text(text: str, heading_prefix: str) -> str:
    """## 見出し以降〜次の ## まで。"""
    lines = text.splitlines()
    buf: list[str] = []
    in_sec = False
    for line in lines:
        if re.match(rf"^##\s*{re.escape(heading_prefix)}", line.strip()):
            in_sec = True
            continue
        if in_sec and re.match(r"^##\s", line.strip()):
            break
        if in_sec:
            buf.append(line)
    return "\n".join(buf)


def _field_in_section(text: str, section_prefix: str, label: str) -> str:
    return _field_after_label(_section_text(text, section_prefix), label)


LISTEN_KEYWORDS = ("見送り候補", "見送り", "保留", "聞く")


def normalize_listen_keyword(raw: str) -> str:
    """「聞く（📌 今日一番のおすすめ）」「保留相当（…）」などの先頭の判定語だけを返す。"""
    v = re.sub(r"^[\s*_「『【]+", "", str(raw or ""))
    for kw in LISTEN_KEYWORDS:
        if v.startswith(kw):
            return kw
    return ""


def _listen_from_conclusion(text: str) -> tuple[str, str]:
    """2026-10 下旬からの Grok 書式（■結論／■総合）から聞く価値を拾う。

    例:
      ■結論
      聞く（📌 今日一番のおすすめ）
    または
      ■総合
      - 判定：保留（番地・擁壁が分かれば再判定）
    戻り値: (判定語, 元の行)。見つからなければ ("", "")。
    """
    in_sec = False
    for line in text.splitlines():
        ls = line.strip()
        if re.match(r"^(#{1,6}\s*|■\s*|【)", ls):
            head = re.sub(r"^(#{1,6}\s*|■\s*|【)", "", ls)
            in_sec = head.startswith(("結論", "総合"))
            continue
        if not in_sec or not ls:
            continue
        body = re.sub(r"^[-*・]\s*", "", ls)
        m = re.match(r"^\**(判定|聞く価値|結論)\**\s*[:：]\s*(.+)$", body)
        cand = m.group(2) if m else (body if body == ls else "")
        kw = normalize_listen_keyword(cand)
        if kw:
            return kw, cand.strip()[:200]
    return "", ""


# 価格（万円）。「1,090万」の先頭桁落ち（090→90万）を防ぐため、数字の途中から拾わない。
# 2026-12-11: 旧式 (\d{2,5})\s*万 が「1,090万」を 90万、「2,500万」を 500万と読んでいた。
_PRICE_OKU = re.compile(
    r"(?<![\d,.])(\d+(?:\.\d+)?)\s*億\s*(?:(\d{1,3}(?:,\d{3})+|\d{1,4})\s*万)?"
)
_PRICE_MAN = re.compile(r"(?<![\d,.])(\d{1,3}(?:,\d{3})+|\d{2,5})\s*万")


def parse_price_man(text: str) -> float | None:
    """本文から最初の価格表記を万円で返す。

    「1,090万」「1,090万円」「1090万」「1億」「1億2,000万」「1.2億」「１，０９０万」に対応。
    カンマ区切りの途中（「1,090」の「090」）や小数の途中からは拾わない。
    """
    import unicodedata

    t = unicodedata.normalize("NFKC", text or "")
    best: tuple[int, float] | None = None
    mo = _PRICE_OKU.search(t)
    if mo:
        v = float(mo.group(1)) * 10000
        if mo.group(2):
            v += float(mo.group(2).replace(",", ""))
        best = (mo.start(), v)
    mm = _PRICE_MAN.search(t)
    if mm and (best is None or mm.start() < best[0]):
        best = (mm.start(), float(mm.group(1).replace(",", "")))
    return best[1] if best else None


def parse_grok_report(text: str) -> dict[str, Any]:
    """Grok 調査レポート（Phase 2a+ 形式）を summary_json.grok に展開。"""
    out: dict[str, Any] = {"source_tag": "grok_bot"}
    loc = _field_after_label(text, "所在")
    if loc:
        out["location"] = loc
    price_raw = _field_after_label(text, "価格_万")
    if price_raw:
        out["price_man_raw"] = price_raw
        pm = re.search(r"(\d+(?:\.\d+)?)", price_raw.replace(",", ""))
        if pm:
            try:
                out["price_man"] = float(pm.group(1))
            except Exception:
                pass
    for key, label in (
        ("land_area", "土地面積"),
        ("building", "建物"),
        ("parking", "駐車場"),
        ("url", "URL"),
    ):
        val = _field_in_section(text, "物件", label) or _field_after_label(text, label)
        if val:
            out[key] = val
    # 土地評価（## 土地評価 セクション）
    land_sec = _section_text(text, "土地評価")
    for key, label in (
        ("land_method", "方式"),
        ("route_price_tsubo", "路線価_万円_坪"),
        ("land_ratio", "倍率"),
        ("land_appraisal_man", "土地積算_万円"),
        ("land100_ratio", "土地値100%_比率"),
        ("land100", "土地値100%判定"),
        ("land_basis_url", "根拠URL"),
    ):
        val = _field_after_label(land_sec, label) if land_sec else _field_after_label(text, label)
        if val:
            out[key] = val
    # ハザード（## ハザード セクション）
    haz_sec = _section_text(text, "ハザード")
    for key, label in (
        ("hazard_survey_url", "調査URL"),
        ("hazard_flood", "洪水"),
        ("hazard_landslide", "土砂"),
        ("hazard_storm_surge", "高潮"),
        ("hazard_inland", "内水"),
        ("hazard_eval", "評価"),
        ("hazard_basis_url", "根拠URL"),
    ):
        val = _field_after_label(haz_sec, label) if haz_sec else ""
        if val:
            out[key] = val
    out["population_eval"] = _field_in_section(text, "人口", "評価") or _field_after_label(
        text, "評価"
    )
    pop_summary = _field_in_section(text, "人口", "表")
    pop_table = ""
    for line in _section_text(text, "人口").splitlines():
        if line.strip().startswith("|"):
            pop_table = (pop_table + "\n" + line).strip()
    if pop_table:
        out["population_table"] = pop_table[:800]
    elif pop_summary:
        out["population_table"] = pop_summary[:800]
    out["listen_value"] = _field_in_section(text, "総合", "聞く価値") or _field_after_label(
        text, "聞く価値"
    )
    if not out["listen_value"]:
        # 新しい書式（■結論 の1行目／- 判定：…）。判定語だけを入れ、元の行は listen_note へ
        kw, raw_line = _listen_from_conclusion(text)
        if kw:
            out["listen_value"] = kw
            out["listen_note"] = raw_line
    out["reason_line"] = _field_in_section(text, "総合", "理由1行") or _field_after_label(
        text, "理由1行"
    )
    # ## 問合せ（S1 portal / KURASHIFT handoff · 2026-08-25）
    inq_sec = _section_text(text, "問合せ")
    for key, label in (
        ("inquiry_action", "inquiry_action"),
        ("agent_email_available", "agent_email_available"),
        ("inquiry_url", "inquiry_url"),
        ("portal", "portal"),
        ("inquiry_sent_at_note", "sent_at"),
        ("inquiry_note", "note"),
    ):
        val = (
            _field_after_label(inq_sec, label)
            if inq_sec
            else _field_after_label(text, label)
        )
        if val:
            out[key] = val.strip()
    # bare key: value lines (YAML-ish)
    if not out.get("inquiry_action"):
        m = re.search(
            r"inquiry_action\s*[:：]\s*(portal_sent|kurashift_handoff|investigate_only)",
            text,
            re.I,
        )
        if m:
            out["inquiry_action"] = m.group(1).lower()
    rid = _field_after_label(text, "report_id")
    if not rid:
        m = re.search(r"report_id:\s*(\S+)", text)
        if m:
            rid = m.group(1)
    if rid:
        out["report_id"] = rid
    return out


def apply_s1_inquiry_fields(
    sb: Any,
    *,
    deal_id: str,
    grok: dict[str, Any],
    gmail_id: str | None = None,
) -> dict[str, Any]:
    """[Grok調査] の inquiry_action を deals.inquiry_* と events に反映。"""
    action = str(grok.get("inquiry_action") or "").strip().lower()
    if not action:
        return {"ok": False, "skipped": "no_inquiry_action"}
    now = datetime.now(timezone.utc).isoformat()
    result: dict[str, Any] = {"ok": True, "action": action, "deal_id": deal_id}

    try:
        from jarvis_kurashift_deal_events import insert_deal_event
        from jarvis_kurashift_re_inquiry import get_deal, update_inquiry
    except Exception as e:
        return {"ok": False, "error": f"import: {e}"}

    deal = get_deal(sb, deal_id)
    if not deal:
        return {"ok": False, "error": "deal not found"}

    if action == "portal_sent":
        update_inquiry(
            sb,
            deal,
            inquiry_status="awaiting_reply",
            inquiry_sent_at=now,
            summary_json={
                "inquiry_channel": "s1_portal",
                "inquiry_url": grok.get("inquiry_url"),
                "portal": grok.get("portal"),
                "s1_inquiry_note": grok.get("inquiry_note"),
                "s1_gmail_id": gmail_id,
            },
        )
        insert_deal_event(
            sb,
            deal_id=deal_id,
            event_type="inquiry_sent",
            summary=f"S1 ポータル問合せ: {(grok.get('inquiry_url') or '')[:80]}",
            actor="s1_portal",
            to_status="awaiting_reply",
            payload={
                "inquiry_action": action,
                "portal": grok.get("portal"),
                "inquiry_url": grok.get("inquiry_url"),
                "gmail_id": gmail_id,
            },
        )
        result["inquiry_status"] = "awaiting_reply"
    elif action == "kurashift_handoff":
        # 正: KURASHIFT／Jarvis が仲介へ第一問合せ待ち（Tier 対象）。
        # 旧バグ: awaiting_grok にすると Tier 除外され「止まって見える」。
        update_inquiry(
            sb,
            deal,
            inquiry_status="awaiting_first_inquiry",
            summary_json={
                "inquiry_channel": "agent_email",
                "inquiry_url": grok.get("inquiry_url"),
                "portal": grok.get("portal"),
                "s1_inquiry_note": grok.get("inquiry_note"),
                "s1_gmail_id": gmail_id,
                "awaiting_kurashift_first_inquiry": True,
                "s1_inquiry_action": "kurashift_handoff",
            },
        )
        insert_deal_event(
            sb,
            deal_id=deal_id,
            event_type="grok_handoff_ready",
            summary="S1: 仲介メール可 → KURASHIFT第一問合せ待ち（awaiting_first_inquiry）",
            actor="s1",
            to_status="awaiting_first_inquiry",
            payload={"inquiry_action": action, "gmail_id": gmail_id},
        )
        result["inquiry_status"] = "awaiting_first_inquiry"
    elif action == "investigate_only":
        insert_deal_event(
            sb,
            deal_id=deal_id,
            event_type="grok_applied",
            summary="S1 調査のみ（問合せなし）",
            actor="s1",
            payload={"inquiry_action": action, "gmail_id": gmail_id},
        )
        result["inquiry_status"] = "none"
    else:
        return {"ok": False, "skipped": f"unknown_action:{action}"}
    return result


def grok_match_score(grok: dict[str, Any], base_score: float) -> float:
    score = base_score
    listen = str(grok.get("listen_value") or "")
    land100 = str(grok.get("land100") or "")
    hazard = str(grok.get("hazard_eval") or "")
    if listen == "聞く":
        score += 4.0
    elif listen == "保留":
        score += 1.5
    elif listen == "見送り":
        score -= 2.0
    if land100 == "聞く":
        score += 2.0
    elif land100 == "見送り":
        score -= 1.5
    if grok.get("land_method") == "路線価" and grok.get("route_price_tsubo"):
        score += 0.5
    if grok.get("parking") == "あり":
        score += 0.5
    if hazard == "除外":
        score -= 4.0
    elif hazard == "注意":
        score -= 1.0
    elif hazard == "OK":
        score += 0.5
    for k in ("hazard_flood", "hazard_landslide", "hazard_storm_surge", "hazard_inland"):
        if str(grok.get(k) or "") == "該当":
            score -= 1.5
            break
    return round(score, 2)


def _setting(name: str) -> str:
    try:
        return personal_value(name).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        return (os.environ.get(name) or "").strip()


def token_dir() -> Path:
    raw = _setting(TOKEN_DIR_ENV)
    return Path(raw).expanduser() if raw else MANUAL


def contact_yaml() -> Path:
    """連絡先一覧。CONTACT_LIST_PATH → ホームの従来の場所 → リポの写し。"""
    raw = _setting(CONTACT_ENV)
    if raw:
        path = Path(raw).expanduser()
        if path.is_file():
            return path
        print(f"# {CONTACT_ENV} のファイルが無い（既定の場所を使う）", file=sys.stderr)
    return CONTACT_YAML if CONTACT_YAML.is_file() else CONTACT_CI


def missing_supabase_envs() -> list[str]:
    return [name for name in SUPABASE_ENVS if not os.environ.get(name)]


def missing_supabase_message(missing: list[str]) -> str:
    return (
        f"設定が足りません: {'・'.join(missing)}（.env.jarvis_private に書き、"
        "set -a && source .env.jarvis_private && set +a をしてから動かしてください）"
    )


def sb_client() -> Any:
    missing = missing_supabase_envs()
    if missing:
        raise SystemExit(missing_supabase_message(missing))
    from supabase import create_client

    return create_client(*(os.environ[name] for name in SUPABASE_ENVS))


def gmail_service(token_name: str):
    path = token_dir() / token_name
    if not path.is_file():
        raise FileNotFoundError(f"Gmail の token が無い: {token_name}（置き場は {TOKEN_DIR_ENV} で変えられる）")
    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def check(*, grok_only: bool = False) -> int:
    """設定と token のファイルだけを見る（通信・書き込みなし。値は出さない）。"""
    ok = True
    missing = missing_supabase_envs()
    if missing:
        ok = False
        print(f"NG Supabase: {missing_supabase_message(missing)}")
    else:
        print("OK Supabase: 設定あり（つながるかは実行時に分かる）")
    sources = ("mail_estate",) if grok_only else ("mail_admin", "mail_estate")
    for name in (TOKEN_BY_SOURCE[source] for source in sources):
        problem = ""
        try:
            data = json.loads((token_dir() / name).read_text(encoding="utf-8"))
            # Credentials.from_authorized_user_file が求める項目
            lacking = [k for k in ("refresh_token", "client_id", "client_secret") if not data.get(k)]
            if lacking:
                problem = f"に {'・'.join(lacking)} が無い（再認可が要る）"
        except FileNotFoundError:
            problem = f"が無い（置き場は {TOKEN_DIR_ENV} で変えられる）"
        except (OSError, ValueError, AttributeError):
            problem = "を読めない"
        if problem:
            ok = False
            print(f"NG token: {name} {problem}")
        else:
            print(f"OK token: {name}（有効かどうかは実行時に分かる）")
    if not grok_only:
        if contact_yaml().is_file():
            print("OK 連絡先一覧: あり")
        else:
            print(f"-- 連絡先一覧: 無い（任意。パートナーの印が付かない。{CONTACT_ENV} で指定できる）")
    return 0 if ok else 1


def _partner_filters() -> tuple[set[str], set[str]]:
    sys.path.insert(0, str(REPO / "scripts"))
    from jarvis_night_triage_general import (  # type: ignore
        load_partner_filters,
        resolve_contact_yaml,
    )

    path = contact_yaml()
    return load_partner_filters(resolve_contact_yaml(path if path.is_file() else None))


def _partner_name_by_email() -> dict[str, str]:
    """email_lower → partner name（YAML）。"""
    import yaml

    path = contact_yaml()
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: dict[str, str] = {}
    for p in data.get("partners") or []:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or p.get("folder") or "").strip()
        if not name:
            continue
        for e in p.get("emails") or []:
            if isinstance(e, str) and "@" in e:
                out[e.strip().lower()] = name
    return out


def _partner_meta(
    hm: dict[str, str],
    emails: set[str],
    domains: set[str],
    name_by_email: dict[str, str],
) -> dict[str, Any]:
    sys.path.insert(0, str(REPO / "scripts"))
    from jarvis_night_triage_general import is_partner_address  # type: ignore

    _, addr = parseaddr(hm.get("from") or "")
    addr = (addr or "").strip().lower()
    if not is_partner_address(addr, emails, domains):
        return {"is_partner": False}
    name = name_by_email.get(addr) or ""
    if not name and "@" in addr:
        dom = addr.split("@", 1)[1]
        for e, n in name_by_email.items():
            if e.endswith("@" + dom):
                name = n
                break
    return {"is_partner": True, "partner_name": name or addr}


def decode_body(payload: dict) -> str:
    parts = [payload]
    texts: list[str] = []
    while parts:
        p = parts.pop()
        body = p.get("body") or {}
        data = body.get("data")
        mime = (p.get("mimeType") or "").lower()
        if data and ("text/plain" in mime or not p.get("parts")):
            try:
                texts.append(base64.urlsafe_b64decode(data).decode("utf-8", "replace"))
            except Exception:
                pass
        for ch in p.get("parts") or []:
            parts.append(ch)
    return "\n".join(texts)[:8000]


def header_map(headers: list[dict]) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in headers or []:
        out[(h.get("name") or "").lower()] = h.get("value") or ""
    return out


def score_text(text: str, criteria_blob: str) -> tuple[float, list[str]]:
    hits: list[str] = []
    score = 0.0
    for city in CITY_HINTS:
        if city in text:
            hits.append(city)
            score += 2.0 if city in criteria_blob or city in ("愛知", "岐阜", "三重") else 1.0
    if re.search(r"戸建|戸建て", text):
        hits.append("戸建")
        score += 3.0
    if re.search(r"土地値", text):
        hits.append("土地値")
        score += 2.0
    if re.search(r"利回り\s*[１２3-9０-９\d]", text) or "利回り" in text:
        hits.append("利回り")
        score += 1.5
    # 価格帯（戸建想定 500〜3500万）
    pm = re.search(r"(\d{2,5})\s*万", text)
    if pm:
        try:
            man = float(pm.group(1))
            if 500 <= man <= 3500:
                hits.append(f"価格帯{int(man)}")
                score += 1.5
            elif man > 8000:
                score -= 1.5
        except Exception:
            pass
    if "万円" in text or pm:
        score += 0.5
    # 区分・都内寄りは減点（東海戸建方針）
    if re.search(r"区分|ワンルーム|都内|東京２３|東京23", text) and not re.search(
        r"戸建|戸建て", text
    ):
        hits.append("区分/都内-")
        score -= 2.0
    if re.search(r"アパート|マンション一棟", text) and not re.search(r"戸建|戸建て", text):
        score -= 0.5
    if re.search(r"RC|鉄骨", text) and not re.search(r"戸建|戸建て", text):
        hits.append("RC")
        score += 0.5
    if "海沿" in text and "除外" not in criteria_blob:
        score -= 0.5
    return score, hits


# 神大家紹介: 受付終了メール（件名先頭など）
UKETSUKE_SHURYO_MARKERS = ("※受付終了※", "＊受付終了＊", "*受付終了*")


def title_has_uketsuke_shuryo(subject: str) -> bool:
    s = subject or ""
    return any(m in s for m in UKETSUKE_SHURYO_MARKERS)


def strip_uketsuke_shuryo_marker(subject: str) -> str:
    s = subject or ""
    for m in UKETSUKE_SHURYO_MARKERS:
        s = s.replace(m, "")
    return re.sub(r"\s+", " ", s).strip()


# 非物件（案内・告知・ダイジェスト等）の件名/本文の型
NON_PROPERTY_NOTICE_MARKERS = (
    "セミナー",
    "説明会",
    "勉強会",
    "講座",
    "ウェビナー",
    "webinar",
    "メルマガ",
    "メールマガジン",
    "ニュースレター",
    "newsletter",
    "ダイジェスト",
    "キャンペーン",
    "イベントのご案内",
    "開催のお知らせ",
    "参加者募集",
)

# 物件要素（1つでもあれば物件扱いのまま）。「戸建」「利回り」単独や「万円」単独は
# セミナー告知にも出るため要素に数えない。
_PROPERTY_ELEMENT_PATTERNS = (
    r"(販売|売出|売買|物件|希望)?価格\s*[：:]?\s*[\d,，]+\s*(万|億)",
    r"[\d,，]+\s*万円\s*(\(|（)?\s*(税込|税抜)?\s*(\)|）)?\s*(で|の)?\s*(売|販売)",
    r"所在地",
    r"(都|道|府|県).{1,8}(市|区|郡|町|村).{0,12}\d+\s*(丁目|番地|-\d)",
    r"[1-9]\s*[SLDK]{1,4}\b",
    r"築\s*\d+\s*年",
    r"(土地|建物|延床|敷地)面積",
    r"\d+(\.\d+)?\s*(㎡|m2|m²|坪)",
    r"(表面|想定)?利回り\s*[：:]?\s*\d+(\.\d+)?\s*[%％]",
    r"(最寄|徒歩)\s*\d*\s*(駅|分)",
)


def has_property_element(text: str) -> bool:
    return any(re.search(p, text or "", re.IGNORECASE) for p in _PROPERTY_ELEMENT_PATTERNS)


def is_non_property_notice(subject: str, text: str) -> bool:
    """案内メール等の非物件か。件名に告知の型があり、かつ件名・本文に物件要素が無い時だけ True。"""
    subj = (subject or "").lower()
    if not any(mk.lower() in subj for mk in NON_PROPERTY_NOTICE_MARKERS):
        return False
    return not has_property_element(f"{subject}\n{text}")


def clearly_out_of_scope(subject: str, text: str, score: float) -> tuple[bool, str]:
    """取込時点で明らかに対象外か（境界候補は False）。"""
    if title_has_uketsuke_shuryo(subject):
        return True, "uketsuke_shuryo"
    if any(n in subject for n in SUBJECT_NOISE):
        return True, "subject_noise"
    if is_non_property_notice(subject, text):
        return True, "non_property_notice"
    has_kodate = bool(re.search(r"戸建|戸建て", text))
    if re.search(r"区分|ワンルーム", text) and not has_kodate:
        return True, "mansion_unit"
    if re.search(r"都内|東京２３|東京23|東京23区", text) and not has_kodate:
        tokai = any(c in text for c in CITY_HINTS)
        if not tokai:
            return True, "tokyo_focus"
    if score < CANDIDATE_SCORE_MIN:
        try:
            from jarvis_kurashift_re_inquiry_rules import should_skip_low_score_auto_pass

            if should_skip_low_score_auto_pass(
                text, score, city_hints=CITY_HINTS, min_score=CANDIDATE_SCORE_MIN
            ):
                return False, ""
        except Exception:
            pass
        return True, "low_score"
    return False, ""


def load_criteria_blob(sb: Any) -> str:
    ver = (
        sb.table("kurashift_buy_plan_versions")
        .select("id")
        .eq("is_canonical", True)
        .limit(1)
        .execute()
    )
    vid = (ver.data or [{}])[0].get("id")
    if not vid:
        return ""
    rows = (
        sb.table("kurashift_buy_plan_criteria")
        .select("raw_text")
        .eq("version_id", vid)
        .execute()
    )
    return "\n".join((r.get("raw_text") or "") for r in (rows.data or []))


def _deal_row_from_message(
    *,
    gmail_id: str,
    source: str,
    subject: str,
    text: str,
    hm: dict[str, str],
    sc: float,
    hits: list[str],
    status: str,
    partner_meta: dict[str, Any] | None = None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    date_hdr = hm.get("date")
    try:
        occurred = parsedate_to_datetime(date_hdr) if date_hdr else datetime.now(timezone.utc)
        if occurred.tzinfo is None:
            occurred = occurred.replace(tzinfo=timezone.utc)
    except Exception:
        occurred = datetime.now(timezone.utc)
    area = next(
        (c for c in CITY_HINTS if c in text and c not in ("愛知", "岐阜県", "三重")),
        None,
    )
    price = parse_price_man(text)
    yld = None
    ym = re.search(r"利回り\s*[：:]?\s*(\d+(?:\.\d+)?)\s*%", text)
    if ym:
        yld = float(ym.group(1)) / 100.0
    sj: dict[str, Any] = {
        "gmail_id": gmail_id,
        "from": hm.get("from", "")[:200],
        "hits": hits,
        "snippet": text[:500],
        "account": source,
    }
    if thread_id:
        # 返信を既存の案件へつなぐ手がかり（jarvis_kurashift_re_sibling_deals・2026-12-28）
        sj["gmail_thread_id"] = str(thread_id)
    if (hm.get("in-reply-to") or "").strip():
        sj["in_reply_to"] = True
    message_id = (hm.get("message-id") or "").strip()
    if message_id and GROK_SUBJECT_PREFIX in (subject or ""):
        # 同じ調査が admin と estate の両方の箱に届く（gmail_id は箱ごとに違う）ので、見分けに使う
        sj["message_id"] = message_id
    apply_kamiooya_intro_fields(
        sj,
        subject=subject or "",
        from_hdr=hm.get("from", ""),
        text=text,
    )
    reply_to_raw = hm.get("reply-to") or hm.get("reply_to") or ""
    if reply_to_raw:
        sj["reply_to"] = str(reply_to_raw)[:200]
    if partner_meta:
        sj["is_partner"] = bool(partner_meta.get("is_partner"))
        if partner_meta.get("partner_name"):
            sj["partner_name"] = partner_meta["partner_name"]
    try:
        from email.utils import parseaddr

        from jarvis_kurashift_vendor_match import match_vendor

        _, from_email = parseaddr(hm.get("from", ""))
        hit = match_vendor(
            from_email or "",
            from_display=hm.get("from", ""),
            subject=subject,
        )
        if hit and hit.get("id"):
            sj["vendor_id"] = hit["id"]
            sj["vendor_name"] = hit.get("name")
    except Exception:
        pass
    return {
        "title": subject[:180],
        "status": status,
        "source": source,
        "area": area,
        "structure": "戸建" if re.search(r"戸建|戸建て", text) else None,
        "price_man": price,
        "yield_pct": yld,
        "match_score": round(sc, 2),
        "summary_json": sj,
        "advice_json": {},
        "first_seen_at": occurred.isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def mark_vendor_reply(row: dict[str, Any]) -> None:
    """自分の問合せへの業者の返信の形なら summary_json に印を残す（アイテム740）。"""
    from jarvis_kurashift_re_reply_shape import FLAG, is_vendor_reply

    if is_vendor_reply(row):
        row["summary_json"][FLAG] = True


# 本文に値段や地名が無いだけで付く理由。業者の返信はこれだけで見送りにしない
REPLY_KEEP_REASONS = ("low_score",)


def keep_vendor_reply(row: dict[str, Any], reason: str) -> bool:
    return reason in REPLY_KEEP_REASONS and bool(row["summary_json"].get("vendor_reply"))


def fetch_account(
    token_name: str,
    source: str,
    *,
    days: int,
    limit: int,
    criteria_blob: str,
    partner_emails: set[str] | None = None,
    partner_domains: set[str] | None = None,
    partner_names: dict[str, str] | None = None,
    report_ids: list[str] | None = None,
    unread_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Returns (candidates_to_review, auto_pass_out_of_scope).

    パートナー差出も評価土俵に載せる（Jarvis partner レーンと併存）。
    report_ids / unread_ids を渡すと、行にしなかった [Grok部長] の gmail_id と、未読の gmail_id を詰める
    （行を作らなくても、これまでどおり既読にするため。既読化は呼び出し側が --apply の時だけ行う）。
    """
    if partner_emails is None or partner_domains is None:
        partner_emails, partner_domains = _partner_filters()
    if partner_names is None:
        partner_names = _partner_name_by_email()
    svc = gmail_service(token_name)
    q = GMAIL_QUERY.format(days=days)
    resp = (
        svc.users()
        .messages()
        .list(userId="me", q=q, maxResults=min(limit, 50))
        .execute()
    )
    keepers: list[dict[str, Any]] = []
    auto_pass: list[dict[str, Any]] = []
    partner_hits = 0
    not_listing: dict[str, int] = {}
    reports_skipped = 0
    for m in resp.get("messages") or []:
        full = (
            svc.users()
            .messages()
            .get(userId="me", id=m["id"], format="full")
            .execute()
        )
        hm = header_map(full.get("payload", {}).get("headers") or [])
        subject = hm.get("subject") or "(無題)"
        if unread_ids is not None and "UNREAD" in (full.get("labelIds") or []):
            unread_ids.add(str(m["id"]))
        if GROK_REPORT_MARK in subject:
            reports_skipped += 1
            if report_ids is not None:
                report_ids.append(str(m["id"]))
            continue
        pmeta = _partner_meta(hm, partner_emails, partner_domains, partner_names)
        if pmeta.get("is_partner"):
            partner_hits += 1
        body = decode_body(full.get("payload") or {})
        text = f"{subject}\n{body}"
        # 自分たちの問合せ依頼の控え・「紹介できる物件はない」返信は物件の行にしない（2026-12-10 松野さん決定）。
        # 行を作らず Gmail の既読も変えない（問合せ依頼は別の担当が読むため）。紹介フォーム由来は対象外
        nl_reason = not_listing_reason(
            subject, body,
            is_intro=is_kamiooya_intro_mail(subject=subject, from_hdr=hm.get("from") or "", text=body),
        )
        if nl_reason:
            not_listing[nl_reason] = not_listing.get(nl_reason, 0) + 1
            continue
        sc, hits = score_text(text, criteria_blob)
        row = _deal_row_from_message(
            gmail_id=m["id"],
            source=source,
            subject=subject,
            text=text,
            hm=hm,
            sc=sc,
            hits=hits,
            status="viewing" if sc >= VIEWING_SCORE_MIN else "info",
            partner_meta=pmeta,
            thread_id=full.get("threadId"),
        )
        mark_vendor_reply(row)
        out, reason = clearly_out_of_scope(subject, text, sc)
        if out and not keep_vendor_reply(row, reason):
            row["status"] = "passed"
            row["summary_json"].update({"auto_pass_reason": reason, "auto_pass_at_ingest": True})
            auto_pass.append(row)
            continue
        keepers.append(row)
    if partner_hits:
        print(
            f"# partner-sourced property mails included: {partner_hits} ({source})",
            file=sys.stderr,
        )
    print(f"# {source}: [Grok部長] の日報を除外={reports_skipped}件", file=sys.stderr)
    if not_listing:
        print(f"# not listing (no row): {not_listing} ({source})", file=sys.stderr)
    keepers.sort(key=lambda x: (-(x["match_score"] or 0), x["title"]))
    auto_pass.sort(key=lambda x: (-(x["match_score"] or 0), x["title"]))
    return keepers, auto_pass


def fetch_grok_mails(
    *,
    days: int,
    limit: int,
    criteria_blob: str,
) -> list[dict[str, Any]]:
    """estate 受信箱の [Grok調査] 件名メールを deals 候補化。"""
    svc = gmail_service("token_estate.json")
    q = GROK_QUERY.format(days=days)
    resp = (
        svc.users()
        .messages()
        .list(userId="me", q=q, maxResults=min(limit, 50))
        .execute()
    )
    keepers: list[dict[str, Any]] = []
    own_handoff_skipped = 0
    for m in resp.get("messages") or []:
        full = (
            svc.users()
            .messages()
            .get(userId="me", id=m["id"], format="full")
            .execute()
        )
        hm = header_map(full.get("payload", {}).get("headers") or [])
        subject = hm.get("subject") or "(無題)"
        if GROK_SUBJECT_PREFIX not in subject:
            continue
        # 自分（estate 等）が送った [KURASHIFT問合せ依頼] の控えは行にしない（重複行の原因・2026-12-13）。
        # 差出人が自分でなければ（相手の返信 Re: 等）今までどおり取り込む。自アドレスは is_self_email の設定に従う
        if HANDOFF_SUBJECT_MARK in subject and is_self_email(hm.get("from") or ""):
            own_handoff_skipped += 1
            continue
        body = decode_body(full.get("payload") or {})
        text = f"{subject}\n{body}"
        grok = parse_grok_report(text)
        sc, hits = score_text(text, criteria_blob)
        sc = grok_match_score(grok, sc)
        listen = str(grok.get("listen_value") or "")
        hazard = str(grok.get("hazard_eval") or "")
        if hazard == "除外" and listen != "聞く":
            status = "passed"
            hits = hits + ["hazard_exclude"]
        elif listen == "見送り" and sc < CANDIDATE_SCORE_MIN:
            status = "passed"
        else:
            status = (
                "viewing"
                if listen == "聞く" or sc >= VIEWING_SCORE_MIN
                else "info"
            )
        row = _deal_row_from_message(
            gmail_id=m["id"],
            source="mail_grok",
            subject=subject,
            text=text,
            hm=hm,
            sc=sc,
            hits=hits + (["grok"] if grok else []),
            status=status,
        )
        sj = dict(row.get("summary_json") or {})
        sj["grok"] = grok
        # inquiry_action → 列にも仮載せ（insert 後に apply_s1_inquiry_fields で確定）
        action = str(grok.get("inquiry_action") or "").strip().lower()
        if action == "portal_sent":
            row["inquiry_status"] = "awaiting_reply"
            sj["inquiry_channel"] = "s1_portal"
        elif action == "kurashift_handoff":
            row["inquiry_status"] = "awaiting_first_inquiry"
            sj["inquiry_channel"] = "grok_handoff"
            sj["awaiting_kurashift_first_inquiry"] = True
        row["summary_json"] = sj
        try:
            from jarvis_kurashift_re_inquiry_rules import inquiry_tier_hint

            hint = inquiry_tier_hint(row)
            if hint is not None:
                sj["inquiry_tier_hint"] = hint
                row["summary_json"] = sj
        except Exception:
            pass
        if grok.get("price_man") is not None:
            row["price_man"] = grok["price_man"]
        loc = str(grok.get("location") or "")
        if loc:
            area = next(
                (c for c in CITY_HINTS if c in loc and c not in ("愛知", "岐阜県", "三重")),
                None,
            )
            if area:
                row["area"] = area
        if re.search(r"戸建|戸建て", text):
            row["structure"] = "戸建"
        keepers.append(row)
    print(f"# mail_grok: 自送信の問合せ依頼を除外={own_handoff_skipped}件", file=sys.stderr)
    keepers.sort(key=lambda x: (-(x["match_score"] or 0), x["title"]))
    return keepers


def _grok_row_keys(row: dict[str, Any]) -> set[str]:
    """mail_grok の行の gmail_id と Message-ID（それ以外の source は空）。"""
    sj = row.get("summary_json")
    if row.get("source") != "mail_grok" or not isinstance(sj, dict):
        return set()
    return {str(v) for v in (sj.get("gmail_id"), sj.get("message_id")) if v}


def grok_rows_first(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """mail_grok を先に並べる（同じ調査の写しより先に行を作るため。それ以外の順は変えない）。"""
    return sorted(rows, key=lambda c: c.get("source") != "mail_grok")


def is_grok_twin_copy(
    row: dict[str, Any], candidates: list[dict[str, Any]], grok_own: set[str]
) -> bool:
    """[Grok調査] の写しで、同じ Message-ID の mail_grok 側が自分の行を持っているか（アイテム668）。

    grok_own は「自分の行を持つ mail_grok」の gmail_id と Message-ID。mail_grok 側が届いていない、
    または過去の行の重複として吸収されて行が無い時は False（写しのほうを取り込む＝調査を落とさない）。
    mail_grok 側（調査の中身を読み取った行）は決して外さない。
    """
    if row.get("source") == "mail_grok" or GROK_SUBJECT_PREFIX not in str(row.get("title") or ""):
        return False
    mid = (row.get("summary_json") or {}).get("message_id")
    if not mid:
        return False
    if mid in grok_own:
        return True
    # Message-ID を残す前に入った mail_grok の行は、今回読んだメールの gmail_id で突き合わせる
    return any(
        mid in keys and keys & grok_own for keys in (_grok_row_keys(c) for c in candidates)
    )


def existing_gmail_ids(sb: Any, grok_own: set[str] | None = None) -> set[str]:
    """既取込 gmail_id を全件ページングで収集（PostgREST 既定上限の窓落ち防止）。

    grok_own を渡すと、自分の行を持つ mail_grok の gmail_id と Message-ID も同じ読み出しで詰める。
    """
    ids: set[str] = set()
    page_size = 1000
    start = 0
    # 安全弁: 約 200k 行まで（現状 ~7k）。超えたら呼び出し側で気づけるよう break。
    max_pages = 200
    for _ in range(max_pages):
        resp = (
            sb.table("kurashift_re_deals")
            .select("source, summary_json")
            .in_("source", ["mail_admin", "mail_estate", "mail_grok"])
            .order("id")
            .range(start, start + page_size - 1)
            .execute()
        )
        rows = resp.data or []
        for r in rows:
            sj = r.get("summary_json") or {}
            if not isinstance(sj, dict):
                continue
            if grok_own is not None:
                grok_own |= _grok_row_keys(r)
            gid = sj.get("gmail_id")
            if gid:
                ids.add(str(gid))
            for dup in sj.get("duplicate_gmail_ids") or []:
                if dup:
                    ids.add(str(dup))
        if len(rows) < page_size:
            break
        start += page_size
    return ids


TITLE_PRICE_WINDOW_DAYS = 7


def _deal_time(d: dict[str, Any]) -> datetime | None:
    """突き合わせ用の時刻（first_seen_at → created_at → updated_at の順）。"""
    for k in ("first_seen_at", "created_at", "updated_at"):
        v = d.get(k)
        if not v:
            continue
        try:
            t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def title_price_key(d: dict[str, Any]) -> str:
    """題名（接頭辞を除く）＋値段。どちらかが空なら空文字（突き合わせしない）。"""
    from jarvis_kurashift_re_deal_dedupe_merge import normalize_title, price_key

    t = normalize_title(str(d.get("title") or ""))
    p = price_key(d.get("price_man"))
    return f"{t}|{p}" if t and p else ""


def build_fingerprint_index(
    sb: Any,
    tp_index: dict[str, list[tuple[datetime | None, str]]] | None = None,
    all_deals: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    """既存 deals の property_fingerprint（未設定は算出）→ deal id。重複マージ済み敗者は除く。

    価格の直しの前に付いた指紋は、今の価格に読み替えて引く（current_fingerprint・アイテム613）。
    tp_index を渡すと、題名＋値段 → [(時刻, deal id)] も同じ1回の読み出しで詰める
    （url: と tp: で指紋が食い違う同一物件を拾う予備の突き合わせ用）。
    """
    from jarvis_kurashift_re_deal_dedupe_merge import current_fingerprint, fetch_all_deals

    index: dict[str, str] = {}
    for d in fetch_all_deals(sb):
        if all_deals is not None:
            all_deals.append(d)
        sj = d.get("summary_json") if isinstance(d.get("summary_json"), dict) else {}
        if sj.get("duplicate_of"):
            continue
        if tp_index is not None and str(d.get("status") or "") != "archived":
            k = title_price_key(d)
            if k:
                tp_index.setdefault(k, []).append((_deal_time(d), str(d.get("id"))))
        fp = current_fingerprint(d)
        if fp.startswith("id:"):
            continue
        index.setdefault(fp, str(d.get("id")))
    return index


def _add_tp(
    tp_index: dict[str, list[tuple[datetime | None, str]]], row: dict[str, Any], deal_id: str
) -> None:
    k = title_price_key(row)
    if k and deal_id:
        tp_index.setdefault(k, []).append((_deal_time(row), deal_id))


def find_title_price_match(
    tp_index: dict[str, list[tuple[datetime | None, str]]],
    row: dict[str, Any],
    *,
    days: int = TITLE_PRICE_WINDOW_DAYS,
) -> str:
    """題名と値段が同じで、時刻の差が days 日以内の既存 deal id（無ければ空文字）。

    mail_grok（url:）と mail_admin（tp:）で指紋が食い違う同一物件を1本にする（アイテム613）。
    時刻が読めない行は突き合わせない（別物件を巻き込まない側に倒す）。
    """
    k = title_price_key(row)
    if not k:
        return ""
    t = _deal_time(row)
    if t is None:
        return ""
    best = ("", None)
    for et, eid in tp_index.get(k, []):
        if et is None:
            continue
        diff = abs((t - et).total_seconds())
        if diff <= days * 86400 and (best[1] is None or diff < best[1]):
            best = (eid, diff)
    return best[0]


def row_fingerprint(row: dict[str, Any]) -> str:
    """新規行の fingerprint（算出不能なら空文字）。dedupe_merge の deal_fingerprint を再利用。"""
    from jarvis_kurashift_re_deal_dedupe_merge import deal_fingerprint

    fp = deal_fingerprint({**row, "property_fingerprint": ""})
    return "" if fp.startswith("id:") else fp


def later_mail_at(prev: Any, mail_at: Any) -> str:
    """既存の last_mail_at とメールの日時の新しいほう（UTC・秒まで。読めなければ prev のまま）。

    画面が文字列のまま新しい順に並べるので、書式をそろえる。日付ヘッダが未来なら今の時刻に丸める。
    """

    def parse(v: Any) -> datetime | None:
        try:
            t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            return None
        return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)

    new = parse(mail_at)
    if new is None:
        return str(prev or "")
    new = min(new, datetime.now(timezone.utc))
    old = parse(prev)
    return max(new, old).isoformat(timespec="seconds") if old else new.isoformat(timespec="seconds")


def reply_link_target(
    row: dict[str, Any], deals: list[dict[str, Any]], messages: list[dict[str, Any]]
) -> tuple[str, str]:
    """mail_grok 以外の行で、つなぐ先の既存案件（無ければ ("", "")）。判定は sibling_deals。"""
    if row.get("source") == "mail_grok":
        return "", ""
    from jarvis_kurashift_re_sibling_deals import (
        find_reply_link,
        outbound_hosts_by_deal,
        threads_by_deal,
    )

    return find_reply_link(
        row, deals, outbound=outbound_hosts_by_deal(messages), threads=threads_by_deal(messages)
    )


def load_deal_messages(sb: Any) -> list[dict[str, Any]]:
    """送受信の記録（宛先・スレッド）。読めない時は空（つなぐ判定は差出の手がかりだけで続ける）。"""
    try:
        return list(
            sb.table("kurashift_re_deal_messages")
            .select("deal_id, direction, to_email, thread_id")
            .execute()
            .data
            or []
        )
    except Exception as e:
        print(f"# deal_messages read FAIL {type(e).__name__}", file=sys.stderr)
        return []


def link_reply_to_deal(sb: Any, deal_id: str, how: str, row: dict[str, Any]) -> None:
    """返信メールを新しい案件にせず、既存の案件へつなぐ（gmail_id を控え、履歴にメモを足す）。

    status・判断・問合せの状態は変えない（見送りの行は見送りのまま）。
    """
    gid = str((row.get("summary_json") or {}).get("gmail_id") or "")
    if gid:
        record_duplicate_gmail(sb, deal_id, gid, row.get("source"), mail_at=row.get("first_seen_at"))
    from jarvis_kurashift_deal_events import insert_deal_event

    insert_deal_event(
        sb,
        deal_id=deal_id,
        event_type="note",
        summary=f"返信を取込（新しい案件にせずつないだ・{how}）: {str(row.get('title') or '')[:80]}",
        actor="jarvis",
        payload={"action": "reply_linked", "how": how, "gmail_id": gid, "source": row.get("source")},
    )


def record_duplicate_gmail(
    sb: Any,
    existing_id: str,
    gmail_id: str,
    source: str | None = None,
    mail_at: Any = None,
) -> None:
    """重複取込メールの gmail_id を既存 deal の summary_json.duplicate_gmail_ids へ追記（再取込防止）。

    mail_at を渡すと summary_json.last_mail_at（最後にメールが届いた日時）も残す。候補一覧の
    「直近」が使う（アイテム613）。status・段階・updated_at は変えない＝見送りの行は見送りのまま。
    """
    cur = (
        sb.table("kurashift_re_deals")
        .select("summary_json")
        .eq("id", existing_id)
        .limit(1)
        .execute()
    )
    rows = cur.data or []
    sj = dict((rows[0].get("summary_json") or {}) if rows else {})
    dups = [str(x) for x in (sj.get("duplicate_gmail_ids") or [])]
    if gmail_id in dups:
        return
    dups.append(gmail_id)
    sj["duplicate_gmail_ids"] = dups
    if source:
        srcs = [str(x) for x in (sj.get("duplicate_sources") or [])]
        if source not in srcs:
            srcs.append(source)
        sj["duplicate_sources"] = srcs
    last = later_mail_at(sj.get("last_mail_at"), mail_at) if mail_at else ""
    if last:
        sj["last_mail_at"] = last
    sb.table("kurashift_re_deals").update({"summary_json": sj}).eq(
        "id", existing_id
    ).execute()


def mark_gmail_message_read(
    source: str, gmail_id: str, *, dry_run: bool = False
) -> dict[str, Any]:
    token_name = TOKEN_BY_SOURCE.get(str(source))
    if not token_name:
        return {"ok": False, "error": f"unknown source: {source}"}
    if dry_run:
        return {"ok": True, "dry_run": True, "gmail_id": gmail_id, "source": source}
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            svc = gmail_service(token_name)
            svc.users().messages().modify(
                userId="me",
                id=str(gmail_id),
                body={"removeLabelIds": ["UNREAD"]},
            ).execute()
            return {"ok": True, "gmail_id": gmail_id, "source": source}
        except Exception as e:
            last_err = e
            if attempt < 2:
                import time

                time.sleep(1.5 * (attempt + 1))
    return {
        "ok": False,
        "error": f"{type(last_err).__name__}: {last_err}" if last_err else "unknown",
        "gmail_id": gmail_id,
        "source": source,
    }


def mark_deal_gmail_read(sb: Any, deal_id: str, *, dry_run: bool = False) -> dict[str, Any]:
    """案件に紐づく Gmail を既読（UNREAD 除去）。admin↔estate 双子も既読。"""
    deal_id = (deal_id or "").strip()
    if not deal_id:
        return {"ok": False, "error": "deal_id required"}
    resp = (
        sb.table("kurashift_re_deals")
        .select("id, title, source, summary_json")
        .eq("id", deal_id)
        .limit(1)
        .execute()
    )
    rows = resp.data or []
    if not rows:
        return {"ok": False, "error": "deal not found"}
    row = rows[0]
    sj = row.get("summary_json") if isinstance(row.get("summary_json"), dict) else {}
    gid = sj.get("gmail_id")
    if not gid:
        return {"ok": True, "skipped": "no_gmail_id", "deal_id": deal_id}
    twin_done = bool(sj.get("gmail_read_twin"))
    if sj.get("gmail_read_at") and twin_done:
        return {
            "ok": True,
            "skipped": "already_read",
            "deal_id": deal_id,
            "gmail_id": gid,
            "gmail_read_at": sj.get("gmail_read_at"),
        }
    source = row.get("source") or sj.get("account") or "mail_admin"
    print(f"使用アカウント: {source} / Gmail API（既読＋双子）")
    from_hdr = str(sj.get("from") or "")
    title = str(row.get("title") or "")
    if sj.get("gmail_read_at") and not twin_done:
        twin = find_twin_gmail_id(
            str(source), str(gid), subject=title, from_hdr=from_hdr
        )
        if twin:
            twin_mark = mark_gmail_message_read(
                twin["source"], twin["gmail_id"], dry_run=dry_run
            )
            twin_mark = {**twin_mark, **twin}
        else:
            twin_mark = {"ok": True, "skipped": "no_twin"}
        marked = {"primary": {"ok": True, "skipped": "already_read"}, "twin": twin_mark}
    else:
        marked = mark_gmail_and_twin_read(
            str(source),
            str(gid),
            subject=title,
            from_hdr=from_hdr,
            dry_run=dry_run,
        )
    if not (marked.get("primary") or {}).get("ok"):
        return {**(marked.get("primary") or {}), "deal_id": deal_id}
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "deal_id": deal_id,
            "gmail_id": gid,
            "source": source,
            "twin": marked.get("twin"),
        }
    read_at = datetime.now(timezone.utc).isoformat()
    sj2 = {**sj, "gmail_read_at": sj.get("gmail_read_at") or read_at}
    twin_info = marked.get("twin") or {}
    if twin_info.get("ok") and twin_info.get("gmail_id"):
        sj2["gmail_read_twin"] = {
            "source": twin_info.get("source"),
            "gmail_id": twin_info.get("gmail_id"),
            "at": read_at,
        }
    elif twin_info.get("skipped") == "no_twin":
        sj2["gmail_read_twin"] = {"skipped": "no_twin", "at": read_at}
    sb.table("kurashift_re_deals").update(
        {
            "summary_json": sj2,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    ).eq("id", deal_id).execute()
    print(
        f"📎 mark_gmail_read: deal={deal_id} gmail_id={gid} source={source} "
        f"twin={twin_info.get('gmail_id') or twin_info.get('skipped')}"
    )
    return {
        "ok": True,
        "deal_id": deal_id,
        "gmail_id": gid,
        "source": source,
        "gmail_read_at": sj2.get("gmail_read_at"),
        "twin": twin_info,
    }


def stamp_row_gmail_read_on_import(c: dict[str, Any]) -> dict[str, Any]:
    """取込直前に Gmail 既読（admin+estate 双子）し、summary_json.gmail_read_at を付与。"""
    sj = dict(c.get("summary_json") or {})
    gid = sj.get("gmail_id")
    if not gid:
        return c
    if sj.get("gmail_read_at") and sj.get("gmail_read_twin"):
        return c
    source = str(c.get("source") or sj.get("account") or "mail_admin")
    title = str(c.get("title") or "")
    from_hdr = str(sj.get("from") or "")
    try:
        if sj.get("gmail_read_at") and not sj.get("gmail_read_twin"):
            twin = find_twin_gmail_id(
                source, str(gid), subject=title, from_hdr=from_hdr
            )
            if twin:
                twin_mark = mark_gmail_message_read(twin["source"], twin["gmail_id"])
                if twin_mark.get("ok"):
                    sj["gmail_read_twin"] = {
                        "source": twin["source"],
                        "gmail_id": twin["gmail_id"],
                        "at": datetime.now(timezone.utc).isoformat(),
                    }
            else:
                sj["gmail_read_twin"] = {
                    "skipped": "no_twin",
                    "at": datetime.now(timezone.utc).isoformat(),
                }
            return {**c, "summary_json": sj}

        marked = mark_gmail_and_twin_read(
            source, str(gid), subject=title, from_hdr=from_hdr
        )
        if not (marked.get("primary") or {}).get("ok"):
            print(
                f"# import mark-read FAIL {gid}: "
                f"{(marked.get('primary') or {}).get('error') or marked}"
            )
            return c
        now = datetime.now(timezone.utc).isoformat()
        sj["gmail_read_at"] = now
        sj["gmail_read_on"] = "import"
        sj["auto_pass_pending_read"] = False
        twin_info = marked.get("twin") or {}
        if twin_info.get("ok") and twin_info.get("gmail_id"):
            sj["gmail_read_twin"] = {
                "source": twin_info.get("source"),
                "gmail_id": twin_info.get("gmail_id"),
                "at": now,
            }
        elif twin_info.get("skipped") == "no_twin":
            sj["gmail_read_twin"] = {"skipped": "no_twin", "at": now}
        return {**c, "summary_json": sj}
    except Exception as e:
        print(f"# import mark-read FAIL {gid}: {type(e).__name__}: {e}")
        return c


def mark_all_imported_gmail_read(
    sb: Any, *, dry_run: bool = False, limit: int = 800
) -> dict[str, Any]:
    """既存 deals で gmail_id あり・未既読または双子未処理を一括既読。"""
    resp = (
        sb.table("kurashift_re_deals")
        .select("id, title, source, summary_json, status")
        .limit(limit)
        .execute()
    )
    pending: list[str] = []
    for row in resp.data or []:
        sj = row.get("summary_json") if isinstance(row.get("summary_json"), dict) else {}
        gid = sj.get("gmail_id")
        if not gid:
            continue
        if sj.get("gmail_read_at") and sj.get("gmail_read_twin"):
            continue
        pending.append(str(row["id"]))
    done = 0
    skipped = 0
    errors: list[str] = []
    for deal_id in pending:
        if dry_run:
            skipped += 1
            continue
        try:
            r = mark_deal_gmail_read(sb, deal_id, dry_run=False)
        except Exception as e:
            errors.append(f"{deal_id}:{type(e).__name__}:{e}")
            continue
        if r.get("ok") and not r.get("skipped"):
            try:
                row2 = (
                    sb.table("kurashift_re_deals")
                    .select("summary_json")
                    .eq("id", deal_id)
                    .limit(1)
                    .execute()
                )
                if row2.data:
                    sj2 = dict(row2.data[0].get("summary_json") or {})
                    if not sj2.get("gmail_read_on"):
                        sj2["gmail_read_on"] = "import_backfill"
                    sb.table("kurashift_re_deals").update(
                        {
                            "summary_json": sj2,
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                        }
                    ).eq("id", deal_id).execute()
            except Exception:
                pass
            done += 1
            import time

            time.sleep(0.15)
        elif r.get("skipped"):
            skipped += 1
        else:
            errors.append(f"{deal_id}:{r.get('error')}")
            import time

            time.sleep(0.3)
    return {
        "ok": len(errors) == 0,
        "dry_run": dry_run,
        "pending": len(pending),
        "marked": done,
        "skipped": skipped,
        "errors": errors[:20],
    }


def backfill_interest_forms(
    sb: Any, *, dry_run: bool = False, limit: int = 200
) -> dict[str, Any]:
    """既存の神大家紹介 deals に interest_form_url を Gmail 全文から埋める。"""
    resp = (
        sb.table("kurashift_re_deals")
        .select("id, title, source, summary_json")
        .ilike("title", "%【神大家】物件紹介%")
        .limit(limit)
        .execute()
    )
    updated = 0
    skipped = 0
    errors: list[str] = []
    for row in resp.data or []:
        sj = dict(row.get("summary_json") or {}) if isinstance(row.get("summary_json"), dict) else {}
        if sj.get("interest_form_url") and sj.get("kamiooya_intro"):
            skipped += 1
            continue
        gid = sj.get("gmail_id")
        source = str(row.get("source") or sj.get("account") or "mail_admin")
        token = TOKEN_BY_SOURCE.get(source)
        if not gid or not token:
            skipped += 1
            continue
        try:
            svc = gmail_service(token)
            full = (
                svc.users()
                .messages()
                .get(userId="me", id=str(gid), format="full")
                .execute()
            )
            hm = _header_map_from_message(full)

            def _walk(p: dict[str, Any]) -> list[str]:
                out: list[str] = []
                data = (p.get("body") or {}).get("data")
                if data:
                    out.append(base64.urlsafe_b64decode(data).decode("utf-8", "replace"))
                for ch in p.get("parts") or []:
                    out.extend(_walk(ch))
                return out

            body = "\n".join(_walk(full.get("payload") or {}))
            before = dict(sj)
            apply_kamiooya_intro_fields(
                sj,
                subject=str(row.get("title") or hm.get("subject") or ""),
                from_hdr=hm.get("from", str(sj.get("from") or "")),
                text=body,
            )
            if sj == before:
                skipped += 1
                continue
            if dry_run:
                updated += 1
                continue
            sb.table("kurashift_re_deals").update(
                {
                    "summary_json": sj,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            ).eq("id", row["id"]).execute()
            updated += 1
        except Exception as e:
            errors.append(f"{row.get('id')}:{type(e).__name__}:{e}")
    return {
        "ok": len(errors) == 0,
        "dry_run": dry_run,
        "scanned": len(resp.data or []),
        "updated": updated,
        "skipped": skipped,
        "errors": errors[:20],
    }


def _dedupe_rank(row: dict[str, Any]) -> tuple[bool, float]:
    return row.get("source") == "mail_grok", float(row.get("match_score") or 0)


def _dedupe_by_gmail(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for c in rows:
        gid = (c.get("summary_json") or {}).get("gmail_id")
        if not gid:
            continue
        prev = by_id.get(gid)
        # estate の [Grok調査] は mail_estate と mail_grok の両方で読む。調査の中身を読み取った mail_grok を残す
        if not prev or _dedupe_rank(c) > _dedupe_rank(prev):
            by_id[gid] = c
    return sorted(by_id.values(), key=lambda x: (-(x["match_score"] or 0), x["title"]))


def _reason_allowlisted(sb: Any, reason: str) -> bool:
    """学習テーブルで allowlisted の理由だけ取込時既読（Phase C）。

    受付終了（uketsuke_shuryo）は固定で自動既読可。
    """
    reason = (reason or "").strip()
    if not reason:
        return False
    if reason == "uketsuke_shuryo":
        return True
    try:
        resp = (
            sb.table("kurashift_auto_pass_learn")
            .select("allowlisted_at, confirm_count, reject_count")
            .eq("reason", reason)
            .limit(1)
            .execute()
        )
        rows = resp.data or []
        if not rows:
            return False
        row = rows[0]
        if row.get("reject_count"):
            return False
        return bool(row.get("allowlisted_at")) and int(row.get("confirm_count") or 0) >= 3
    except Exception:
        return False


def _mark_stage(deal_id: Any, to_stage: str) -> None:
    """段階（依頼デッキ）を書く。失敗しても取込を止めない（safe_set_stage がログ1行）。"""
    try:
        from jarvis_deal_stage import safe_set_stage

        safe_set_stage(deal_id, to_stage, actor="jarvis_kurashift_property_mail_match")
    except Exception as e:  # noqa: BLE001
        print(f"# deal_stage import/書き込み失敗: {type(e).__name__}", file=sys.stderr)


def pass_deals_with_uketsuke_shuryo(
    sb: Any, *, also_pass_siblings: bool = True
) -> dict[str, int]:
    """件名に受付終了がある候補を passed にし、元紹介（マーカー無し）も合わせて見送り。"""
    now = datetime.now(timezone.utc).isoformat()
    active = (
        sb.table("kurashift_re_deals")
        .select("id, title, status, summary_json")
        .in_("status", ["info", "viewing"])
        .limit(500)
        .execute()
    )
    closed_cores: list[str] = []
    passed_direct = 0
    for row in active.data or []:
        title = str(row.get("title") or "")
        if not title_has_uketsuke_shuryo(title):
            continue
        core = strip_uketsuke_shuryo_marker(title)
        if core:
            closed_cores.append(core)
        sj = dict(row.get("summary_json") or {})
        sj["auto_pass_reason"] = "uketsuke_shuryo"
        sj["auto_pass_at_ingest"] = True
        sj["uketsuke_shuryo_passed_at"] = now
        sb.table("kurashift_re_deals").update(
            {
                "status": "passed",
                "summary_json": sj,
                "updated_at": now,
            }
        ).eq("id", row["id"]).execute()
        _mark_stage(row["id"], "passed")
        passed_direct += 1

    passed_siblings = 0
    if also_pass_siblings and closed_cores:
        still = (
            sb.table("kurashift_re_deals")
            .select("id, title, status, summary_json")
            .in_("status", ["info", "viewing"])
            .limit(500)
            .execute()
        )
        for row in still.data or []:
            title = str(row.get("title") or "")
            if title_has_uketsuke_shuryo(title):
                continue
            stripped = strip_uketsuke_shuryo_marker(title)
            hit = False
            for core in closed_cores:
                if not core or len(core) < 12:
                    continue
                if stripped == core or core in title or stripped in core:
                    hit = True
                    break
            if not hit:
                continue
            sj = dict(row.get("summary_json") or {})
            sj["auto_pass_reason"] = "uketsuke_shuryo_sibling"
            sj["uketsuke_shuryo_passed_at"] = now
            sb.table("kurashift_re_deals").update(
                {
                    "status": "passed",
                    "summary_json": sj,
                    "updated_at": now,
                }
            ).eq("id", row["id"]).execute()
            _mark_stage(row["id"], "passed")
            passed_siblings += 1

    return {
        "passed_direct": passed_direct,
        "passed_siblings": passed_siblings,
        "closed_cores": len(closed_cores),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="物件紹介メール → KURASHIFT の案件候補（詳しい使い方はファイル先頭の説明）")
    ap.add_argument("--days", type=int, default=120, help="何日前までのメールを読むか（既定 120）")
    ap.add_argument("--limit", type=int, default=40, help="1つの箱から読む数（既定 40・50 まで）")
    ap.add_argument("--check", action="store_true", help="設定と token の確認だけ（通信・書き込みなし）")
    ap.add_argument("--dry-run", action="store_true", help="読むだけ（取込の既定。案件の書き込み・既読付けなし）")
    ap.add_argument("--apply", action="store_true", help="案件へ書き込み、取り込んだメールを既読にする")
    ap.add_argument(
        "--mark-read-deal-id",
        default="",
        help="案件IDの Gmail を既読（UNREAD除去）。取込と併用しない",
    )
    ap.add_argument(
        "--grok-only",
        action="store_true",
        help="[Grok調査] メールのみ取込（estate）",
    )
    ap.add_argument(
        "--pass-uketsuke-existing",
        action="store_true",
        help="既存候補で件名に※受付終了※があるものを passed（＋元紹介も見送り）",
    )
    ap.add_argument(
        "--mark-read-all-imported",
        action="store_true",
        help="既に deals にあるが gmail_read_at 未（または双子未）の案件を一括既読",
    )
    ap.add_argument(
        "--backfill-interest-forms",
        action="store_true",
        help="神大家物件紹介の既存 deals に interest_form_url を全文から埋める",
    )
    args = ap.parse_args()

    if args.check:
        return check(grok_only=args.grok_only)

    if args.mark_read_deal_id:
        sb = sb_client()
        result = mark_deal_gmail_read(sb, args.mark_read_deal_id, dry_run=args.dry_run)
        print(f"KURASHIFT_RESULT:{json.dumps(result, ensure_ascii=False)}")
        if not result.get("ok"):
            return 1
        return 0

    if args.mark_read_all_imported:
        sb = sb_client()
        result = mark_all_imported_gmail_read(
            sb, dry_run=args.dry_run or not args.apply
        )
        print(f"📎 mark_read_all_imported: {result}")
        print("KURASHIFT_RESULT:" + json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1

    if args.backfill_interest_forms:
        sb = sb_client()
        result = backfill_interest_forms(
            sb, dry_run=args.dry_run or not args.apply
        )
        print(f"📎 backfill_interest_forms: {result}")
        print("KURASHIFT_RESULT:" + json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1

    if args.pass_uketsuke_existing:
        sb = sb_client()
        if args.dry_run and not args.apply:
            active = (
                sb.table("kurashift_re_deals")
                .select("id, title, status")
                .in_("status", ["info", "viewing"])
                .limit(500)
                .execute()
            )
            hits = [
                r
                for r in (active.data or [])
                if title_has_uketsuke_shuryo(str(r.get("title") or ""))
            ]
            print(f"# dry-run uketsuke candidates={len(hits)}")
            for r in hits[:20]:
                print(f"  · {r.get('status')} {(r.get('title') or '')[:80]}")
            print(
                "KURASHIFT_RESULT:"
                + json.dumps({"dry_run": True, "hits": len(hits)}, ensure_ascii=False)
            )
            return 0
        result = pass_deals_with_uketsuke_shuryo(sb)
        print(f"📎 uketsuke_shuryo pass: {result}")
        print("KURASHIFT_RESULT:" + json.dumps(result, ensure_ascii=False))
        return 0

    if not args.apply:
        args.dry_run = True

    print("使用アカウント: admin（主）+ estate（補完）+ mail_grok（estate） / Gmail API")
    sb = sb_client()
    criteria_blob = load_criteria_blob(sb)
    candidates: list[dict[str, Any]] = []
    auto_pass_all: list[dict[str, Any]] = []
    report_mails: list[tuple[str, str]] = []
    unread_ids: set[str] = set()
    boxes = 1 if args.grok_only else 3
    no_token = 0
    if not args.grok_only:
        for token, source in (
            ("token_livingsupport.json", "mail_admin"),
            ("token_estate.json", "mail_estate"),
        ):
            report_ids: list[str] = []
            try:
                keepers, auto_pass = fetch_account(
                    token, source, days=args.days, limit=args.limit, criteria_blob=criteria_blob,
                    report_ids=report_ids, unread_ids=unread_ids,
                )
                print(
                    f"# {source}: candidates={len(keepers)} auto_pass={len(auto_pass)}"
                )
                candidates.extend(keepers)
                auto_pass_all.extend(auto_pass)
                report_mails.extend((source, gid) for gid in report_ids)
            except Exception as e:
                no_token += isinstance(e, FileNotFoundError)
                print(f"# {source}: FAIL {type(e).__name__}: {e}")
    try:
        grok_rows = fetch_grok_mails(
            days=args.days, limit=args.limit, criteria_blob=criteria_blob
        )
        print(f"# mail_grok: candidates={len(grok_rows)}")
        candidates.extend(grok_rows)
    except Exception as e:
        no_token += isinstance(e, FileNotFoundError)
        print(f"# mail_grok: FAIL {type(e).__name__}: {e}")
    if no_token == boxes:
        print(
            "Gmail の token がどれも無いので止めました（何も書いていません）。--check で足りない物を確かめてください",
            file=sys.stderr,
        )
        return 2

    uniq = _dedupe_by_gmail(candidates)
    uniq_pass = _dedupe_by_gmail(auto_pass_all)
    keep_ids = {(c.get("summary_json") or {}).get("gmail_id") for c in uniq}
    uniq_pass = [
        c
        for c in uniq_pass
        if (c.get("summary_json") or {}).get("gmail_id") not in keep_ids
    ]
    print(f"# unique_candidates={len(uniq)} unique_auto_pass={len(uniq_pass)}")
    for c in uniq[:12]:
        print(
            f"  - [{c['match_score']}] {c['source']} {c.get('area') or '-'} {c['title'][:70]}"
        )
    for c in uniq_pass[:8]:
        reason = (c.get("summary_json") or {}).get("auto_pass_reason")
        print(
            f"  × auto_pass[{reason}] [{c['match_score']}] {c['source']} {c['title'][:60]}"
        )

    if args.dry_run and not args.apply:
        print(
            "📎 property_mail_match: dry-run（--apply で deals 反映・"
            "取込成功分は Gmail 既読）"
        )
        print(
            "KURASHIFT_RESULT:"
            + json.dumps(
                {
                    "candidates": len(uniq),
                    "auto_pass": len(uniq_pass),
                    "dry_run": True,
                },
                ensure_ascii=False,
            )
        )
        return 0

    # 行は作らないが、これまでどおり既読にする（未読の時だけ）
    for source, report_id in report_mails:
        if report_id in unread_ids:
            mark_gmail_message_read(source, report_id)

    grok_own: set[str] = set()
    seen = existing_gmail_ids(sb, grok_own)
    twin_skipped = 0
    tp_index: dict[str, list[tuple[datetime | None, str]]] = {}
    all_deals: list[dict[str, Any]] = []
    fp_index = build_fingerprint_index(sb, tp_index, all_deals)
    deal_messages = load_deal_messages(sb)
    fp_skipped = 0
    reply_linked = 0
    inserted = 0
    import_read = 0
    for c in grok_rows_first(uniq):
        gid = (c.get("summary_json") or {}).get("gmail_id")
        if gid in seen:
            continue
        if is_grok_twin_copy(c, uniq, grok_own):
            twin_skipped += 1
            if gid in unread_ids:
                mark_gmail_message_read(str(c.get("source")), str(gid))
            continue
        fp = row_fingerprint(c)
        dup_id = fp_index.get(fp, "") if fp else ""
        if not dup_id:
            dup_id = find_title_price_match(tp_index, c)
        if dup_id:
            # 同一物件（fingerprint 一致、または題名＋値段が同じで7日以内）は新規 insert しない。
            # メールは既読にして再取込を防ぐ
            c = stamp_row_gmail_read_on_import(c)
            if (c.get("summary_json") or {}).get("gmail_read_at"):
                import_read += 1
            if gid:
                try:
                    record_duplicate_gmail(
                        sb, dup_id, str(gid), c.get("source"), mail_at=c.get("first_seen_at")
                    )
                except Exception as e:
                    print(f"# duplicate_gmail record FAIL {type(e).__name__}: {e}")
                seen.add(gid)
            fp_skipped += 1
            continue
        link_id, how = reply_link_target(c, all_deals, deal_messages)
        if link_id:
            # 業者の返信（同じスレッド、または同じ業者・値段・地名の Re:）は既存の案件へつなぐ（2026-12-28）
            c = stamp_row_gmail_read_on_import(c)
            if (c.get("summary_json") or {}).get("gmail_read_at"):
                import_read += 1
            try:
                link_reply_to_deal(sb, link_id, how, c)
            except Exception as e:
                print(f"# reply_link record FAIL {type(e).__name__}: {e}")
            if gid:
                seen.add(gid)
            if fp:
                fp_index.setdefault(fp, link_id)
            reply_linked += 1
            continue
        if fp:
            c = {**c, "property_fingerprint": fp}
        c = stamp_row_gmail_read_on_import(c)
        if (c.get("summary_json") or {}).get("gmail_read_at"):
            import_read += 1
        ins = sb.table("kurashift_re_deals").insert(c).execute()
        inserted += 1
        grok_own |= _grok_row_keys(c)
        _mark_stage((ins.data or [{}])[0].get("id"), "candidate")
        if gid:
            seen.add(gid)
        new_row_id = str((ins.data or [{}])[0].get("id") or "")
        if fp:
            fp_index[fp] = new_row_id
        _add_tp(tp_index, c, new_row_id)
        try:
            from jarvis_kurashift_deal_events import insert_deal_event

            new_id = (ins.data or [{}])[0].get("id")
            if new_id:
                et = "grok_applied" if c.get("source") == "mail_grok" else "created"
                insert_deal_event(
                    sb,
                    deal_id=str(new_id),
                    event_type=et,
                    summary=f"取込: {c.get('title', '')[:80]}",
                    actor="jarvis",
                    to_status=str(c.get("status") or "info"),
                    payload={"source": c.get("source"), "match_score": c.get("match_score")},
                )
                if c.get("source") == "mail_grok":
                    grok = (c.get("summary_json") or {}).get("grok") or {}
                    if isinstance(grok, dict) and grok.get("inquiry_action"):
                        try:
                            apply_s1_inquiry_fields(
                                sb,
                                deal_id=str(new_id),
                                grok=grok,
                                gmail_id=str(gid) if gid else None,
                            )
                        except Exception as e:
                            print(
                                f"# s1_inquiry_apply FAIL {new_id}: {type(e).__name__}: {e}"
                            )
        except Exception:
            pass

    auto_inserted = 0
    auto_read = 0
    for c in uniq_pass:
        gid = (c.get("summary_json") or {}).get("gmail_id")
        if not gid or gid in seen:
            continue
        if is_grok_twin_copy(c, uniq, grok_own):
            twin_skipped += 1
            if gid in unread_ids:
                mark_gmail_message_read(str(c.get("source")), str(gid))
            continue
        sj = dict(c.get("summary_json") or {})
        sj["auto_pass_pending_read"] = False
        row = stamp_row_gmail_read_on_import({**c, "summary_json": sj, "status": "passed"})
        if (row.get("summary_json") or {}).get("gmail_read_at"):
            auto_read += 1
            reason = str((row.get("summary_json") or {}).get("auto_pass_reason") or "")
            if reason and _reason_allowlisted(sb, reason):
                sj2 = dict(row.get("summary_json") or {})
                sj2["auto_pass_allowlisted_read"] = True
                row["summary_json"] = sj2
        fp = row_fingerprint(row)
        dup_id = fp_index.get(fp, "") if fp else ""
        if not dup_id:
            dup_id = find_title_price_match(tp_index, row)
        if fp and fp in fp_index or dup_id:
            fp_skipped += 1
            if dup_id:
                try:
                    # 自動で見送りになるメール（受付終了・対象外など）なので、last_mail_at は動かさない
                    record_duplicate_gmail(sb, dup_id, str(gid), row.get("source"))
                except Exception as e:
                    print(f"# duplicate_gmail record FAIL {type(e).__name__}: {e}")
            seen.add(gid)
            continue
        if (row.get("summary_json") or {}).get("vendor_reply"):
            # 対象外の語で見送りになる返信も、元の案件が分かる時は別の行にせずつなぐ（アイテム740）
            link_id, how = reply_link_target(row, all_deals, deal_messages)
            if link_id:
                try:
                    link_reply_to_deal(sb, link_id, how, row)
                except Exception as e:
                    print(f"# reply_link record FAIL {type(e).__name__}: {e}")
                seen.add(gid)
                reply_linked += 1
                continue
        if fp:
            row["property_fingerprint"] = fp
        ins_pass = sb.table("kurashift_re_deals").insert(row).execute()
        auto_inserted += 1
        _mark_stage((ins_pass.data or [{}])[0].get("id"), "passed")
        seen.add(gid)
        new_pass_id = str((ins_pass.data or [{}])[0].get("id") or "")
        if fp:
            fp_index[fp] = new_pass_id
        _add_tp(tp_index, row, new_pass_id)
        if new_pass_id:
            # 自動見送りの挿入にも created を残す（無いと履歴の起点が欠ける。アイテム813）
            try:
                from jarvis_kurashift_deal_events import insert_created_event_once

                insert_created_event_once(
                    sb,
                    deal_id=new_pass_id,
                    summary=f"取込（自動見送り）: {str(row.get('title') or '')[:80]}",
                    actor="jarvis",
                    to_status="passed",
                    payload={
                        "source": row.get("source"),
                        "match_score": row.get("match_score"),
                        "auto_pass_reason": (row.get("summary_json") or {}).get(
                            "auto_pass_reason"
                        ),
                    },
                )
            except Exception as e:
                print(f"# created event FAIL {new_pass_id}: {type(e).__name__}: {e}")

    print(f"# [Grok調査] mail_grok と同じ調査の写しを除外={twin_skipped}件", file=sys.stderr)

    uketsuke_pass = pass_deals_with_uketsuke_shuryo(sb)

    promoted = 0
    existing = (
        sb.table("kurashift_re_deals")
        .select("id, status, match_score")
        .eq("status", "info")
        .limit(500)
        .execute()
    )
    for row in existing.data or []:
        sc = float(row.get("match_score") or 0)
        if sc >= VIEWING_SCORE_MIN:
            sb.table("kurashift_re_deals").update(
                {"status": "viewing", "updated_at": datetime.now(timezone.utc).isoformat()}
            ).eq("id", row["id"]).execute()
            promoted += 1
    print(
        f"📎 property_mail_match: inserted={inserted} import_marked_read={import_read} "
        f"auto_pass_inserted={auto_inserted} auto_pass_marked_read={auto_read} "
        f"uketsuke_passed={uketsuke_pass.get('passed_direct', 0)}+"
        f"{uketsuke_pass.get('passed_siblings', 0)} "
        f"skipped_existing={len(uniq) + len(uniq_pass) - inserted - auto_inserted} "
        f"fingerprint_dup_skipped={fp_skipped} "
        f"reply_linked={reply_linked} "
        f"promoted_to_viewing={promoted}"
    )
    print(
        "KURASHIFT_RESULT:"
        + json.dumps(
            {
                "inserted": inserted,
                "import_marked_read": import_read,
                "auto_pass_inserted": auto_inserted,
                "auto_pass_marked_read": auto_read,
                "fingerprint_dup_skipped": fp_skipped,
                "reply_linked": reply_linked,
                "promoted": promoted,
            },
            ensure_ascii=False,
        )
    )
    if args.apply:
        try:
            from jarvis_kurashift_re_cleanup import run_cleanup
            cleanup_res = run_cleanup(sb, dry_run=False)
            print(f"# auto_cleanup_after_ingest applied={cleanup_res.get('applied_count', 0)}")
        except Exception as e:
            print(f"# auto_cleanup_after_ingest soft-fail: {e}", file=sys.stderr)

        try:
            from jarvis_kurashift_obsidian_pick_sync import sync_obsidian_picks
            s3_synced = sync_obsidian_picks(apply=True)
            print(f"# auto_s3_sync_after_ingest synced={len(s3_synced)}")
        except Exception as e:
            print(f"# auto_s3_sync_after_ingest soft-fail: {e}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
