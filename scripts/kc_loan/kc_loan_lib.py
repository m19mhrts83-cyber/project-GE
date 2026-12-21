"""融資情報DB（jarvis-dashboard の kc_loan_items）の共通処理。

このファイルは決まり（正規化・検査・ハッシュ・書き込み）だけを持ち、融資の中身・会員の情報は持たない。
中身は Mac のリポ外の非公開フォルダ（既定 ~/.local/share/kc_loan_private）と DB にだけ置く。
決まりの正本はリポ外の非公開の手順書。直したら RULES_VERSION を上げる。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path

RULES_VERSION = "kc-loan-rules/4"
SCHEMA_VERSION = "kc_loan_items/1"
PRIVATE_DIR = Path(os.environ.get("KC_LOAN_PRIVATE_DIR") or Path.home() / ".local/share/kc_loan_private")

PREFS = ["北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県", "栃木県", "群馬県", "埼玉県", "千葉県",
         "東京都", "神奈川県", "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県", "岐阜県", "静岡県", "愛知県", "三重県",
         "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県", "鳥取県", "島根県", "岡山県", "広島県", "山口県", "徳島県",
         "香川県", "愛媛県", "高知県", "福岡県", "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県"]
# 県名が無く市名だけの時に使う（政令市・県庁所在地の一部）。決まり v2 で追加。
CITY_PREF = {"札幌": "北海道", "仙台": "宮城県", "さいたま": "埼玉県", "千葉市": "千葉県", "横浜": "神奈川県", "川崎市": "神奈川県",
             "相模原": "神奈川県", "新潟市": "新潟県", "静岡市": "静岡県", "浜松": "静岡県", "名古屋": "愛知県", "京都市": "京都府",
             "大阪市": "大阪府", "堺市": "大阪府", "神戸": "兵庫県", "岡山市": "岡山県", "広島市": "広島県", "北九州": "福岡県",
             "福岡市": "福岡県", "熊本市": "熊本県"}

# 金融機関の種類（決まり §3）。上から順に当てる。名前の一部で当てる。
LENDER_TYPE_RULES = [
    ("公庫", ["公庫"]),
    ("保証会社", ["保証協会のみ"]),
    ("ノンバンク", ["AG", "アイフル", "L&F", "Ｌ＆Ｆ", "アセットファイナンス", "出光", "セゾンファンデックス", "日本ファイナンス",
                   "オリコ", "オリエント", "SBIエステート", "ジャックス", "アプラス", "三井住友トラスト・ローン", "クレジット"]),
    ("ネット銀行", ["auじぶん", "じぶん銀行", "楽天銀行", "住信SBI", "PayPay", "ソニー銀行", "GMOあおぞら", "UI銀行", "みんなの銀行", "SBI新生"]),
    ("メガ", ["三井住友銀行", "三菱UFJ", "みずほ", "りそな", "埼玉りそな"]),
    ("信金", ["信用金庫", "信金"]),
    ("信組", ["信用組合", "信組"]),
    ("第二地銀", ["東日本銀行", "東和銀行", "神奈川銀行", "みなと銀行", "関西みらい", "静岡中央", "名古屋銀行", "あいち銀行",
                 "愛知銀行", "中京銀行", "徳島大正", "香川銀行", "愛媛銀行", "トマト銀行", "西京銀行", "福岡中央", "佐賀共栄",
                 "長崎銀行", "熊本銀行", "豊和銀行", "宮崎太陽", "南日本銀行", "沖縄海邦", "大光銀行", "長野銀行", "富山第一",
                 "福邦銀行", "きらやか", "仙台銀行", "北日本銀行", "福島銀行", "大東銀行", "栃木銀行", "東京スター",
                 "きらぼし", "北洋銀行", "島根銀行", "高知銀行"]),
    ("その他", ["オリックス", "スルガ", "SMBC信託", "信託銀行", "労働金庫", "ろうきん", "JA", "農協"]),
    ("地銀", ["銀行"]),
]

PURPOSE_RULES = [
    ("reform", ["リフォーム", "改修", "修繕"]),
    ("fees", ["諸費用"]),
    ("co_collateral", ["共同担保", "共担"]),
    ("operating", ["運転資金", "ビジネスローン", "ビジネスクイック", "無担保"]),
    ("refinance", ["借換", "借り換え", "肩代わり"]),
    ("other", ["設備資金", "民泊", "記載なし", "ジャストサポート", "保証協会付き融資", "その他"]),
    ("property", ["物件本体", "物件", "プロパー", "アパートローン", "収益", "不動産"]),
]

HONORIFIC = re.compile(r"[一-龥ぁ-んァ-ヶA-Za-z]{1,8}(さん|様|氏|くん|君)")


def nfkc(s: str | None) -> str:
    return unicodedata.normalize("NFKC", s or "").strip()


def lender_type_of(name: str) -> str:
    n = nfkc(name)
    for t, keys in LENDER_TYPE_RULES:
        for k in keys:
            if nfkc(k) in n:
                return t
    return "その他"


BRANCH = re.compile(r"([^\s/／・(（)）]+?(支店|本店営業部|営業部|センター|出張所))")
GUAR = re.compile(r"[(（]([^)）]*(保証|プロパー)[^)）]*)[)）]")


def split_lender(raw: str) -> tuple[str, str | None, str | None]:
    """金融機関の欄 → (lender_key, lender_branch, guarantor)。複数の時は最初の金融機関を key にする。"""
    s = nfkc(raw)
    s = re.sub(r"^(金融機関)", "", s)
    s = re.sub(r"[(（]原資料表記[)）]", "", s)
    guarantor = None
    g = GUAR.search(s)
    if g:
        guarantor = g.group(1)
        s = (s[: g.start()] + s[g.end():]).strip()
    if "経由:" in s or "経由：" in s:
        s = re.split(r"経由[:：]", s, maxsplit=1)[1]
    first = re.split(r"[/／・、]", s)[0].strip() if not re.match(r"^[^/／]+支店", s) else s
    branch = None
    b = BRANCH.search(first)
    if b:
        branch = b.group(1)
        first = first[: b.start()].strip()
    first = re.sub(r"\s+.*$", "", first) if " " in first else first
    key = first.strip()
    key = {"静銀": "静岡銀行", "滋賀銀": "滋賀銀行", "AG": "AGビジネスサポート"}.get(key, key)
    return key, branch, guarantor


MAN = re.compile(r"(\d+(?:\.\d+)?)\s*(億|万)")


def parse_amount(raw: str):
    s = nfkc(raw).replace(",", "")
    s = re.sub(r"^融資額", "", s)
    if not s or "記載なし" in s and not MAN.search(s):
        return None, None, "not_stated"
    if "不承認" in s or "否決" in s or s.startswith("融資不可"):
        return None, None, "declined"
    if "年収" in s and not MAN.search(s):
        return None, None, "rule_not_amount"
    outside = re.sub(r"[(（][^)）]*[)）]", "", s)
    if MAN.search(outside):
        s = outside  # 括弧の中の内訳（物件＋手数料など）は使わない
    vals = []
    # 「1.8～1.85億円」の前の数に単位が無い時は後ろの単位を使う
    for m in re.finditer(r"(\d+(?:\.\d+)?)(?:\s*[～~\-]\s*(\d+(?:\.\d+)?))?\s*(億|万)", s):
        unit = 100_000_000 if m.group(3) == "億" else 10_000
        vals.append(round(float(m.group(1)) * unit))
        if m.group(2):
            vals.append(round(float(m.group(2)) * unit))
    # 「1億6,975万円」の形
    for m in re.finditer(r"(\d+)億(\d+)万", s):
        vals.append(int(m.group(1)) * 100_000_000 + int(m.group(2)) * 10_000)
    vals = [v for v in vals if v > 0]
    if not vals:
        return None, None, "not_stated"
    if re.search(r"(最低|以上|から|～$|~$)", s) and len(vals) == 1:
        return vals[0], None, None
    if re.search(r"(上限|最大|まで|MAX)", s) and len(vals) == 1:
        return None, vals[0], None
    return min(vals), max(vals), None


def parse_rate(raw: str):
    s = nfkc(raw)
    s = re.sub(r"^金利", "", s)
    if not s or s == "記載なし":
        return None, None, "not_stated"
    s2 = re.sub(r"(団信[^%]*?|＋|\+)\s*\d+(\.\d+)?%", "", s) if "=" not in s and "＝" not in s else s
    s2 = re.sub(r"\d+(\.\d+)?%\s*(上昇|アップ|引上げ|引き上げ)", "", s2)
    vals = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)(?:%?\s*[～~\-]\s*(\d+(?:\.\d+)?))?%", s2):
        vals.append(float(m.group(1)))
        if m.group(2):
            vals.append(float(m.group(2)))
    for m in re.finditer(r"(\d+)%?(台|前半|後半|前後)", s2):
        v = float(m.group(1))
        lo, hi = {"台": (v, v + 0.99), "前半": (v, v + 0.5), "後半": (v + 0.5, v + 0.99), "前後": (v, v)}[m.group(2)]
        vals += [lo, hi]
    vals = [v for v in vals if 0.5 <= v <= 20]
    if not vals:
        return None, None, "not_stated"
    return min(vals), max(vals), None


def parse_term(raw: str):
    s = nfkc(raw)
    s = re.sub(r"^融資期間", "", s)
    if not s or s == "記載なし":
        return None, None, "not_stated"
    if re.search(r"築年数|耐用|－築|-築", s) and not re.search(r"最大\d+年|最長\d+年|\d+年以内", s):
        return None, None, "formula"
    s2 = re.sub(r"(築\d+年|\d{4}年|\d+年(から|より)?築)", "", s)
    vals = [int(m.group(1)) for m in re.finditer(r"(\d+)\s*年", s2)]
    vals = [v for v in vals if 1 <= v <= 50]
    if not vals:
        return None, None, "not_stated"
    lo, hi = min(vals) * 12, max(vals) * 12
    if re.search(r"(最長|最大|MAX|以内|まで)", s) and len(vals) == 1:
        return None, hi, None
    return lo, hi, None


def purpose_of(raw: str) -> str:
    s = nfkc(raw)
    for p, keys in PURPOSE_RULES:
        if any(k in s for k in keys):
            return p
    return "other"


def info_kind_of(note: str, amount_min, amount_max, section: str | None) -> str:
    n = nfkc(note)
    if re.search(r"金利.{0,10}(上昇|アップ|引上|引き上|変更|改定)|金利上昇|手数料アップ", n):
        return "rate_change"
    if amount_min or amount_max or re.search(r"(本審査|仮審査|承認|実行|不承認|否決|NG|融資不可|審査結果|決裁)", n):
        return "case"
    if "ヒアリング" in n or (section and "ヒアリング" in section):
        return "hearing"
    return "policy"


def pref_of(text: str) -> str | None:
    t = nfkc(text)
    for i, p in enumerate(PREFS):
        if p in t:
            return f"{i + 1:02d}"
    for c, p in CITY_PREF.items():
        if c in t:
            return f"{PREFS.index(p) + 1:02d}"
    return None


def scrub(text: str | None) -> str | None:
    """会員の名前（〇〇さん・様・氏）を消す。番地は持たない。"""
    if not text:
        return text
    t = HONORIFIC.sub("（会員）", nfkc(text))
    t = re.sub(r"\d+-\d+(-\d+)?", "", t)
    return t


def hms_to_sec(s: str | None) -> int | None:
    if not s:
        return None
    m = re.search(r"(?:(\d+):)?(\d{1,2}):(\d{2})", s)
    if not m:
        return None
    return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def content_hash(row: dict) -> str:
    keys = ["source_type", "source_ref", "item_no", "cycle_month", "lender_key", "lender_branch", "loan_amount_jpy_min",
            "loan_amount_jpy_max", "rate_pct_min", "rate_pct_max", "term_months_min", "term_months_max", "loan_purpose",
            "info_kind", "note", "comment_id", "extract_run_id"]
    payload = json.dumps({k: row.get(k) for k in keys}, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


REQUIRED = ["source_type", "source_ref", "item_no", "info_month", "cycle_month", "category", "lender_type", "loan_purpose",
            "info_kind", "extract_run_id"]


def validate(row: dict) -> list[str]:
    errs = [f"missing:{k}" for k in REQUIRED if row.get(k) in (None, "")]
    for k in ["loan_amount_jpy_min", "loan_amount_jpy_max", "rate_pct_min", "rate_pct_max", "term_months_min", "term_months_max"]:
        v = row.get(k)
        if v is not None and v <= 0:
            errs.append(f"nonpositive:{k}")
    for a, b in [("loan_amount_jpy_min", "loan_amount_jpy_max"), ("rate_pct_min", "rate_pct_max"), ("term_months_min", "term_months_max")]:
        if row.get(a) is not None and row.get(b) is not None and row[a] > row[b]:
            errs.append(f"minmax:{a}")
    for k in ["note", "category", "lender_key", "lender_branch"]:
        if row.get(k) and re.search(r"(さん|様|氏)(?![一-龥])", row[k]):
            errs.append(f"honorific:{k}")
        if row.get(k) and re.search(r"@|\b\d{2,4}-\d{2,4}-\d{3,4}\b", row[k]):
            errs.append(f"contact:{k}")
    return errs


def jarvis_client():
    from supabase import create_client
    env = Path.home() / "git-repos/.env.jarvis_private"
    vals = {}
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip().strip('"').strip("'")
    url = os.environ.get("JARVIS_SUPABASE_URL") or vals.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or vals.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が読めない（値は表示しない）")
    return create_client(url, key)


def write_private(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str))
    os.chmod(path, 0o600)
