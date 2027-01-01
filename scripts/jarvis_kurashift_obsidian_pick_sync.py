#!/usr/bin/env python3
"""KURASHIFT — Obsidian ☆Real_Estate_Pick (S3需給三次・ペルソナ) 成果物を
Supabase kurashift_re_deals に同期・投影するスクリプト。

目的:
  Obsidian に書いた S3（需給・ペルソナ）調査ノートを、案件台帳 kurashift_re_deals の
  summary_json.s3_investigation へ写し、利回り・土地値の目安（yield_info／land_info）も
  組み立てる。内見ボード・判断画面がそれを読む。

入力:
  ローカルの ☆Real_Estate_Pick フォルダの *_S3.md（frontmatter の type: s3_supply だけ）。
  先に Google Drive 側の同じフォルダから、新しい・欠けている・空のスタブのファイルを
  ローカルへ写す（--skip-drive-import で写さない）。名前に「旧」を含むものは読まない。
出力:
  標準出力に照合結果（[MATCH]／[SKIP] と件数）。
  --apply の時だけ: kurashift_re_deals を更新（info→viewing、awaiting_grok→has_reply も）、
  依頼デッキの段階、ノートの frontmatter へ deal_id の書き戻し、sync_meta への記録。
  --apply なし（dry-run）では Supabase へ書かない（読みだけ。Drive→ローカルの取込は行う）。
終了コード: 0 成功（1件の取込・添付の読みの失敗は WARN で続ける）

必要な設定（名前は config/personal.example.env。実値は .env.jarvis_private を source して渡す）:
  JARVIS_SUPABASE_URL／JARVIS_SUPABASE_SERVICE_ROLE_KEY … 台帳の読み書き（値は環境変数から
    読むだけ。表示・ログに出さない）
  KURASHIFT_PICK_DIR … ローカルの ☆Real_Estate_Pick（任意。無ければ JARVIS_OBSIDIAN_VAULT の下、
    それも無ければ $HOME/Documents/500_Obsidian_r1 の下の従来の場所）
  KURASHIFT_PICK_DRIVE_DIRS … Drive 側の取込元（任意。os.pathsep 区切りで複数可）
  KURASHIFT_PICK_GDRIVE_ACCOUNT … 取込元の Google Drive のアカウント（任意。無ければ既出の
    GMAIL_ADMIN_EMAIL。どちらも環境変数 → .env.jarvis_private の順。どちらも無ければ
    $HOME/Library/CloudStorage/GoogleDrive-* を全部探す）

画面: ブラウザは開かない（Selenium も使わない。画面なし・SSH・launchd でそのまま動く。
  headless の切替は不要）。Python は PyYAML・supabase の入った物なら何でもよい。

実行例（リポの checkout で。既出の JARVIS_PYTHON_MAC）:
  set -a; source .env.jarvis_private; set +a
  PY="${JARVIS_PYTHON_MAC:-python3}"
  "$PY" scripts/jarvis_kurashift_obsidian_pick_sync.py --print-paths
  "$PY" scripts/jarvis_kurashift_obsidian_pick_sync.py --skip-drive-import   # 読むだけ
  "$PY" scripts/jarvis_kurashift_obsidian_pick_sync.py            # dry-run（Drive 取込あり）
  "$PY" scripts/jarvis_kurashift_obsidian_pick_sync.py --apply    # 本番（朝の Mac 更新が呼ぶ）
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

import subprocess
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_cloud_file import copy_cloud  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

REPO = Path(__file__).resolve().parents[1]

PICK_DIR_ENV = "KURASHIFT_PICK_DIR"
VAULT_ENV = "JARVIS_OBSIDIAN_VAULT"
DRIVE_DIRS_ENV = "KURASHIFT_PICK_DRIVE_DIRS"
GDRIVE_ACCOUNT_ENV = "KURASHIFT_PICK_GDRIVE_ACCOUNT"
GDRIVE_ACCOUNT_FALLBACK_ENV = "GMAIL_ADMIN_EMAIL"

VAULT_REL_DEFAULT = Path("Documents/500_Obsidian_r1")
PICK_REL = Path("01_Journaling/☆Real_Estate_Pick")
CLOUD_STORAGE_REL = Path("Library/CloudStorage")
GDRIVE_GLOB = "GoogleDrive-*"
# Drive 上の vault（今の正本 → 旧退避）。この順で探す
DRIVE_VAULT_RELS = (
    Path("マイドライブ/500_Obsidian_r1"),
    Path("マイドライブ/999_Obsidian_旧退避_202608"),
)


def default_pick_dir(
    env: Mapping[str, str] | None = None, home: Path | None = None
) -> Path:
    """ローカル正本: KURASHIFT_PICK_DIR → JARVIS_OBSIDIAN_VAULT/<PICK_REL> → $HOME/Documents/500_Obsidian_r1/<PICK_REL>。"""
    env = os.environ if env is None else env
    explicit = (env.get(PICK_DIR_ENV) or "").strip()
    if explicit:
        return Path(explicit).expanduser()
    vault = (env.get(VAULT_ENV) or "").strip()
    if vault:
        return Path(vault).expanduser() / PICK_REL
    return (home or Path.home()) / VAULT_REL_DEFAULT / PICK_REL


def drive_candidates(
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    account: str | None = None,
) -> list[Path]:
    """Drive 側の取込元。KURASHIFT_PICK_DRIVE_DIRS → アカウントの Drive → GoogleDrive-* 全部。

    account を省くと KURASHIFT_PICK_GDRIVE_ACCOUNT → GMAIL_ADMIN_EMAIL を
    （環境変数 → .env.jarvis_private の順で）読む。値は表示しない。
    """
    env = os.environ if env is None else env
    explicit = (env.get(DRIVE_DIRS_ENV) or "").strip()
    if explicit:
        return [Path(x.strip()).expanduser() for x in explicit.split(os.pathsep) if x.strip()]
    if account is None:
        account = (
            personal_value(GDRIVE_ACCOUNT_ENV) or personal_value(GDRIVE_ACCOUNT_FALLBACK_ENV)
        ).strip()
    cloud = (home or Path.home()) / CLOUD_STORAGE_REL
    if account:
        roots = [cloud / f"GoogleDrive-{account}"]
    else:
        roots = sorted(cloud.glob(GDRIVE_GLOB)) if cloud.is_dir() else []
    return [r / rel / PICK_REL for r in roots for rel in DRIVE_VAULT_RELS]


OBSIDIAN_DIR = default_pick_dir()


def mask_account(path: Path | str) -> str:
    """表示用: GoogleDrive-<アカウント> を GoogleDrive-… に伏せる（アカウントを画面・ログに出さない）。"""
    return re.sub(r"GoogleDrive-[^/]+", "GoogleDrive-…", str(path))


def _local_is_empty_stub(dst: Path) -> bool:
    """0byte、または 200byte 未満で frontmatter が無いローカルファイルは空スタブ扱い。"""
    dst_size = dst.stat().st_size
    if dst_size == 0:
        return True
    if dst_size < 200:
        try:
            head = dst.read_text(encoding="utf-8", errors="replace")[:80]
            return not head.lstrip().startswith("---")
        except OSError:
            return True
    return False


def copy_reason(src: Path, dst: Path) -> str:
    """Drive→ローカルへ写す理由（missing／empty-stub override／newer）。写さないなら空文字。"""
    if not dst.exists():
        return "missing"
    # 空スタブ（0byte / frontmatter無し）は mtime が新しくても Drive 本文で上書き
    if _local_is_empty_stub(dst) and src.stat().st_size > dst.stat().st_size:
        return "empty-stub override"
    if src.stat().st_mtime > dst.stat().st_mtime + 2:
        return "newer"
    return ""


def import_from_google_drive(
    local_dir: Path | None = None, sources: Sequence[Path] | None = None
) -> list[Path]:
    """Google Drive 上の ☆Real_Estate_Pick からローカル正本に新規/更新ファイルを自動インポート"""
    local_dir = OBSIDIAN_DIR if local_dir is None else local_dir
    sources = drive_candidates() if sources is None else sources
    imported: list[Path] = []
    local_dir.mkdir(parents=True, exist_ok=True)

    for d_dir in sources:
        if not d_dir.exists():
            continue
        for src in d_dir.glob("*_S3.md"):
            if "旧" in src.name:
                continue
            dst = local_dir / src.name
            reason = copy_reason(src, dst)
            if reason:
                # Drive 未ダウンロード（EDEADLK）は次回に回す。1 件で同期全体を落とさない
                if not copy_cloud(src, dst):
                    continue
                imported.append(dst)
                print(f"# Imported from Drive to Local ({reason}): {src.name}")
                retag_py = REPO / "scripts" / "jarvis_obsidian_ogd_retag.py"
                if retag_py.exists():
                    try:
                        rel_path = f"{PICK_REL.as_posix()}/{src.name}"
                        subprocess.run(
                            [sys.executable, str(retag_py), rel_path],
                            cwd=str(REPO),
                            capture_output=True,
                            timeout=30,
                            check=False,
                        )
                    except Exception as e:
                        print(f"  [WARN] OGD retag soft-fail: {e}")
    return imported


def sb_client() -> Any:
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


def parse_s5_line(line: str) -> dict[str, str]:
    """年代=30代〜40代前半 / 間取り=4DK / 家賃帯=5.0-6.0万 / 駐車場=要 / 層=ファミリー を分解"""
    res: dict[str, str] = {}
    if not line:
        return res
    parts = [p.strip() for p in line.split("/") if p.strip()]
    for p in parts:
        if "=" in p:
            k, v = p.split("=", 1)
            k, v = k.strip(), v.strip()
            if "年代" in k:
                res["age"] = v
            elif "間取り" in k:
                res["layout"] = v
            elif "家賃" in k:
                res["rent_range"] = v
            elif "駐車" in k:
                res["parking"] = v
            elif "層" in k:
                res["target_class"] = v
    return res


def parse_s3_file(path: Path) -> dict[str, Any] | None:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
        print(f"  [WARN] utf-8 replace: {path.name}")
    fm_match = re.match(r"^---\n(.*?)\n---\n(.*)", text, re.DOTALL)
    if not fm_match:
        return None
    fm_text, body = fm_match.group(1), fm_match.group(2)
    try:
        fm = yaml.safe_load(fm_text) or {}
    except Exception:
        fm = {}

    if fm.get("type") != "s3_supply":
        return None

    verdict = str(fm.get("verdict") or "").strip().lower()
    address = str(fm.get("address") or "").strip()
    city = str(fm.get("city") or "").strip()
    deal_id = fm.get("deal_id")
    if deal_id:
        deal_id = str(deal_id).strip()
    s5_line = str(fm.get("s5_line") or "").strip()
    updated = str(fm.get("updated") or "").strip()
    # 保守の想定家賃（万円/月）。内見ボードの指値ライン計算に使う
    rent_conservative_man: float | None = None
    try:
        rc = fm.get("rent_conservative_man")
        if rc not in (None, ""):
            rent_conservative_man = float(rc)
    except (TypeError, ValueError):
        rent_conservative_man = None

    # Verdict reason
    verdict_reason = ""
    v_m = re.search(r"判定:\s*\*\*?(\w+)\*\*?\n-\s*理由1行:\s*(.*?)(?=\n##|\Z)", body, re.DOTALL)
    if v_m:
        verdict_reason = v_m.group(2).strip()
    else:
        v_m2 = re.search(r"- 理由1行:\s*(.*?)(?=\n##|\Z)", body, re.DOTALL)
        if v_m2:
            verdict_reason = v_m2.group(1).strip()

    # Hearing questions
    questions: list[str] = []
    # 見出しは「## ヒアリング確認リスト」「## …（宛先などの但し書き）」「-[ヒアリング確認リスト]」「## -[…]」の形がある
    h_m = re.search(
        r"^(?:##[ \t]*(?:-\[)?|-\[)ヒアリング確認リスト[^\n]*\n(.*?)(?=^##|^-\[|^判定:|\Z)",
        body, re.DOTALL | re.MULTILINE,
    )
    if h_m:
        for q in re.findall(r"^\d+\.\s*(.*?)$", h_m.group(1), re.MULTILINE):
            q_clean = q.strip()
            if q_clean:
                questions.append(q_clean)

    # 内見で確かめること（現地・地場仲介でしか分からない点。hold 理由とは分ける）
    viewing_checks: list[str] = []
    vc_m = re.search(r"## 内見で確かめること\n+(.*?)(?=\n##|\Z)", body, re.DOTALL)
    if vc_m:
        for q in re.findall(r"^\d+\.\s*(.*?)$", vc_m.group(1), re.MULTILINE):
            if q.strip():
                viewing_checks.append(q.strip())

    # Key attributes from bullets
    expected_rent = ""
    key_risk = ""
    portal_url = ""
    structure = ""

    rent_m = re.search(r"- 家賃:\s*([^\n]+)", body)
    if rent_m:
        expected_rent = rent_m.group(1).strip()

    risk_m = re.search(r"- 本線リスク:\s*([^\n]+)", body)
    if risk_m:
        key_risk = risk_m.group(1).strip()
    elif "メモ: がけ条例" in body:
        key_risk = "がけ条例（愛知県建築基準条例第8条・再建築制限要確認）"

    url_m = re.search(r"- (?:売|URL):\s*(https?://[^\s\n]+)", body)
    if url_m:
        portal_url = url_m.group(1).strip()

    prop_m = re.search(r"- 物件:\s*([^\n]+)", body)
    if prop_m:
        structure = prop_m.group(1).strip()
    else:
        struct_m = re.search(r"- 構造・間取り:\s*([^\n]+)", body)
        if struct_m:
            structure = struct_m.group(1).strip()

    persona = parse_s5_line(s5_line)

    verdict_labels = {
        "go": "内見GO（机上の否定材料なし）",
        "hold": "保留（机上の情報不足・仲介へ確認）",
        "pass": "見送り",
    }

    return {
        "filename": path.name,
        "obsidian_path": f"{PICK_REL.as_posix()}/{path.name}",
        "verdict": verdict,
        "verdict_label": verdict_labels.get(verdict, verdict.upper()),
        "verdict_reason": verdict_reason,
        "address": address,
        "city": city,
        "deal_id": deal_id,
        "s5_persona_line": s5_line,
        "persona": persona,
        "expected_rent": expected_rent,
        "key_risk": key_risk,
        "structure": structure,
        "hearing_questions": questions,
        "viewing_checks": viewing_checks,
        "rent_conservative_man": rent_conservative_man,
        "portal_url": portal_url,
        "updated_at": updated,
    }


_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


MATCH_STATUSES = ["info", "viewing", "offer", "passed"]
# 地名照合に要る列だけ（本体の行は勝った1件だけ id で取り直す）。select(*) は1行約1.9KB。
MATCH_COLUMNS = "id,title,status"
MATCH_PAGE_SIZE = 1000


def load_match_candidates(sb: Any, page_size: int = MATCH_PAGE_SIZE) -> list[dict[str, Any]]:
    """照合候補を全件、列を絞ってページ送りで取る（1000行で打ち切らない）。読むだけ。"""
    rows: list[dict[str, Any]] = []
    start = 0
    while True:
        res = (
            sb.table("kurashift_re_deals")
            .select(MATCH_COLUMNS)
            .in_("status", MATCH_STATUSES)
            .order("id")
            .range(start, start + page_size - 1)
            .execute()
        )
        page = (res.data if res is not None else None) or []
        rows.extend(page)
        if len(page) < page_size:
            return rows
        start += page_size


def find_matching_deal(
    sb: Any,
    s3_data: dict[str, Any],
    candidates: list[dict[str, Any]] | None = None,
    cache: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """candidates＝取得済みの候補（取得しない）。cache＝空の dict を渡すと、必要になった時に
    1度だけ取ってその中へ置き、以後使い回す（1回の実行でメモ毎に取り直さない）。どちらも無ければ毎回取る。"""
    deal_id = s3_data.get("deal_id")
    # frontmatter に「未取得」等のプレースホルダが入ることがある。uuid 以外で照会すると
    # 22P02 で同期全体が落ちる（毎回の inbox_poll で再発）ため、住所照合へ回す。
    if deal_id and _UUID_RE.match(deal_id):
        res = sb.table("kurashift_re_deals").select("*").eq("id", deal_id).maybe_single().execute()
        if res is not None and res.data:  # 0 件は res が None（maybe_single）
            return res.data

    # Match by keywords in address/filename
    addr = s3_data.get("address") or ""
    fn = s3_data.get("filename") or ""
    combined = f"{addr} {fn}"
    
    keywords: list[str] = []
    # ファイル名から日付やプレフィックスを除いた地名トークン
    parts = fn.replace(".md", "").split("_")
    for p in parts:
        if p and not re.match(r"^\d{4}-\d{2}-\d{2}$", p) and p not in ("S3", "S5", "Grok"):
            if len(p) >= 2:
                keywords.append(p)

    # 住所から町名・字名を抽出
    town_m = re.findall(r"([一-龥ぁ-んァ-ヶ]{2,}(?:町|字|丁目)?)", addr)
    for tm in town_m:
        if tm not in ("愛知県", "岐阜県", "三重県", "静岡県") and len(tm) >= 2:
            keywords.append(tm)

    # 重複除去
    keywords = list(dict.fromkeys(keywords))
    if not keywords:
        return None

    # Query deals across candidate/active statuses
    deals = candidates
    if deals is None and cache is not None:
        if "rows" not in cache:
            cache["rows"] = load_match_candidates(sb)
        deals = cache["rows"]
    if deals is None:
        deals = load_match_candidates(sb)

    best_deal = None
    best_score = 0
    for d in deals:
        t = d.get("title") or ""
        score = sum(1 for kw in keywords if kw in t)
        # アクティブなものを少し優先
        if d.get("status") in ("info", "viewing"):
            score += 0.5
        if score > best_score:
            best_score = score
            best_deal = d

    if best_score >= 1.0 and best_deal is not None:
        if "summary_json" in best_deal:  # 全列の行が渡された（読み終えた台帳など）
            return best_deal
        res = sb.table("kurashift_re_deals").select("*").eq("id", best_deal["id"]).maybe_single().execute()
        return res.data if res is not None and res.data else None
    return None


def sync_obsidian_picks(
    apply: bool = False, drive_import: bool = True, local_dir: Path | None = None
) -> list[dict[str, Any]]:
    local_dir = OBSIDIAN_DIR if local_dir is None else local_dir
    # Google Drive 側の新規・更新ファイルをまずローカル正本へ自動インポート
    if drive_import:
        import_from_google_drive(local_dir)

    sb = sb_client()
    md_files = sorted(local_dir.glob("*_S3.md"))
    
    cache: dict[str, Any] = {}  # 候補は最初に必要になった時に1度だけ取り、この実行の間使い回す
    results = []
    for p in md_files:
        if "旧" in p.name:
            continue
        data = parse_s3_file(p)
        if not data:
            continue
        
        deal = find_matching_deal(sb, data, cache=cache)
        if not deal:
            print(f"[SKIP] No matching deal for {p.name} (addr={data['address']})")
            continue
        
        deal_id = deal["id"]
        title = deal.get("title") or ""
        print(f"[MATCH] {p.name} -> deal_id={deal_id} title={title[:40]}")
        
        sj = deal.get("summary_json") or {}
        if not isinstance(sj, dict):
            sj = {}
            
        # Update s3_investigation payload
        data = dict(data)
        data["synced_at"] = datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat()
        data["source_file"] = p.name
        sj["s3_investigation"] = data

        # Fetch and cache attachments from kurashift_re_deal_attachments
        try:
            att_res = (
                sb.table("kurashift_re_deal_attachments")
                .select("id, filename, mime_type, size_bytes, storage_path, payload")
                .eq("deal_id", deal_id)
                .order("created_at")
                .execute()
            )
            cached_atts = []
            for a in att_res.data or []:
                p_load = a.get("payload") or {}
                open_url = p_load.get("drive_web_view_link") or p_load.get("drive_web_content_link")
                cached_atts.append({
                    "id": a.get("id"),
                    "filename": a.get("filename"),
                    "open_url": open_url,
                    "mime_type": a.get("mime_type"),
                    "size_bytes": a.get("size_bytes"),
                    "kind": p_load.get("kind"),
                })
            sj["attachments"] = cached_atts
        except Exception as e:
            print(f"  [WARN] Failed to fetch attachments for {deal_id}: {e}")

        # Compute structured yield info
        price_man = deal.get("price_man")
        yield_pct = deal.get("yield_pct")
        if yield_pct and yield_pct > 0:
            sj["yield_info"] = {
                "type": "confirmed",
                "yield_pct": float(yield_pct),
                "label": f"表面 {yield_pct}%",
                "source": "マイソク確定",
            }
        elif price_man and price_man > 0:
            rent_text = data.get("expected_rent") or ""
            # If multi-unit / total rent is specified (e.g. 2棟合計 4.0–6.0万 or 本線5.0万), prefer total
            total_m = re.search(r"(?:2棟合計|合計|2棟計)\s*([\d.]+)\s*[–〜~\-]\s*([\d.]+)万", rent_text)
            single_total_m = re.search(r"(?:2棟合計|合計|2棟計)[^。\n]*?本線\s*([\d.]+)万", rent_text)
            
            if total_m:
                r1 = float(total_m.group(1))
                r2 = float(total_m.group(2))
                y1 = round((r1 * 12 / price_man) * 100, 1)
                y2 = round((r2 * 12 / price_man) * 100, 1)
                sj["yield_info"] = {
                    "type": "estimated",
                    "yield_range": f"{y1}%〜{y2}%",
                    "label": f"想定 {y1}%〜{y2}%",
                    "monthly_rent_range": f"{r1}〜{r2}万円/月",
                    "source": f"S3需給本線試算 (2棟計{r1}〜{r2}万/月)",
                }
            elif single_total_m:
                r = float(single_total_m.group(1))
                y = round((r * 12 / price_man) * 100, 1)
                sj["yield_info"] = {
                    "type": "estimated",
                    "yield_pct": y,
                    "label": f"想定 {y}%",
                    "monthly_rent_yen": int(r * 10000),
                    "source": f"S3需給本線試算 (2棟計{r}万/月)",
                }
            else:
                # Check for range: e.g. "5.0–5.5万"
                rm = re.search(r"([\d.]+)\s*[–〜~\-]\s*([\d.]+)万", rent_text)
                if rm:
                    r1 = float(rm.group(1))
                    r2 = float(rm.group(2))
                    y1 = round((r1 * 12 / price_man) * 100, 1)
                    y2 = round((r2 * 12 / price_man) * 100, 1)
                    sj["yield_info"] = {
                        "type": "estimated",
                        "yield_range": f"{y1}%〜{y2}%",
                        "label": f"想定 {y1}%〜{y2}%",
                        "monthly_rent_range": f"{r1}〜{r2}万円/月",
                        "source": f"S3需給本線試算 (家賃{r1}〜{r2}万/月)",
                    }
                else:
                    sm = re.search(r"(?:本線|合計)?\s*([\d.]+)万", rent_text)
                    if sm:
                        r = float(sm.group(1))
                        y = round((r * 12 / price_man) * 100, 1)
                        sj["yield_info"] = {
                            "type": "estimated",
                            "yield_pct": y,
                            "label": f"想定 {y}%",
                            "monthly_rent_yen": int(r * 10000),
                            "source": f"S3需給本線試算 (家賃{r}万/月)",
                        }

        # Compute structured land value info
        grok_data = sj.get("grok") or {}
        raw_ratio = grok_data.get("land100_ratio") or grok_data.get("land_ratio") or sj.get("land100_ratio")
        ratio_str = None
        ratio_num = None
        if raw_ratio:
            rm = re.search(r"(\d+(?:\.\d+)?)\s*%", str(raw_ratio))
            if rm:
                ratio_num = float(rm.group(1))
                ratio_str = f"{int(round(ratio_num))}%"
            elif isinstance(raw_ratio, (int, float)):
                val = raw_ratio * 100 if raw_ratio <= 3 else raw_ratio
                ratio_num = float(val)
                ratio_str = f"{int(round(ratio_num))}%"

        # Check s3 text if not found
        if not ratio_str:
            s3_blob = json.dumps(data, ensure_ascii=False)
            rm = re.search(r"土地値\s*(\d+(?:\.\d+)?)\s*%", s3_blob)
            if rm:
                ratio_num = float(rm.group(1))
                ratio_str = f"{int(round(ratio_num))}%"

        raw_appraisal = grok_data.get("land_appraisal_man") or sj.get("land_appraisal_man")
        app_str = None
        app_num = None
        if raw_appraisal:
            am = re.search(r"([\d,]+(?:\.\d+)?)", str(raw_appraisal))
            if am:
                val_clean = am.group(1).replace(",", "")
                app_num = float(val_clean)
                app_str = f"{int(round(app_num)):,}万円"
        elif ratio_num and price_man:
            app_num = round((ratio_num / 100.0) * float(price_man))
            app_str = f"{int(round(app_num)):,}万円"

        route_tsubo = grok_data.get("route_price_tsubo")
        tsubo_str = None
        if route_tsubo:
            clean_tsubo = str(route_tsubo).strip()
            tm = re.search(r"(約?[\d.]+)万?.*?（([0-9]+[A-Za-z])=", clean_tsubo)
            if tm:
                tsubo_str = f"{tm.group(1)}万/坪 ({tm.group(2)})"
            else:
                tsubo_str = clean_tsubo[:18]

        land_area = grok_data.get("land_area")
        method = grok_data.get("land_method") or "路線価"
        basis_url = grok_data.get("land_basis_url")

        if ratio_str or app_str:
            sj["land_info"] = {
                "ratio_str": ratio_str,
                "ratio_num": ratio_num,
                "appraisal_man_str": app_str,
                "appraisal_num": app_num,
                "tsubo_price_str": tsubo_str,
                "land_area": land_area,
                "method": method,
                "basis_url": basis_url,
            }
            if ratio_str:
                sj["land100_ratio"] = ratio_str

        # Also ensure status is 'viewing' if currently 'info'
        updates: dict[str, Any] = {
            "summary_json": sj,
        }
        if deal.get("status") == "info":
            updates["status"] = "viewing"
        # Grok依頼中 → 詳細調査反映済み（返信あり扱いでパイプラインを進める）
        # 7日の時間切れで自分の問合せ側へ回した物件（grok_timeout_at あり）は、後から来た調査結果を
        # 足すだけにして inquiry_status は変えない（アイテム813。自分の問合せが先なら上書きしない）
        if deal.get("inquiry_status") == "awaiting_grok" and not sj.get("grok_timeout_at"):
            updates["inquiry_status"] = "has_reply"
            
        results.append({
            "deal_id": deal_id,
            "title": title,
            "filename": p.name,
            "verdict": data["verdict"],
            "updates": updates,
        })
        
        if apply:
            sb.table("kurashift_re_deals").update(updates).eq("id", deal_id).execute()
            print(f"  -> Applied update to deal {deal_id}")
            if updates.get("inquiry_status") == "has_reply":
                try:  # 段階（依頼デッキ）。失敗しても反映を止めない
                    from jarvis_deal_stage import safe_set_stage

                    safe_set_stage(
                        deal_id, "replied", actor="jarvis_kurashift_obsidian_pick_sync",
                        only_if_null_or_before=True,
                    )
                except Exception as e:  # noqa: BLE001
                    print(f"# deal_stage import/書き込み失敗: {type(e).__name__}")
            
            # Optionally write back deal_id to obsidian file frontmatter if missing
            if not data.get("deal_id"):
                content = p.read_bytes().decode("utf-8", errors="replace")
                if re.search(r"^deal_id:\s*", content, re.MULTILINE):
                    new_content = re.sub(
                        r"^deal_id:\s*.*$",
                        f"deal_id: {deal_id}",
                        content,
                        count=1,
                        flags=re.MULTILINE,
                    )
                else:
                    new_content = re.sub(
                        r"(^---\n)",
                        rf"\1deal_id: {deal_id}\n",
                        content,
                        count=1,
                    )
                if new_content != content:
                    p.write_bytes(new_content.encode("utf-8"))
                    print(f"  -> Updated frontmatter deal_id in {p.name}")

    if apply:
        try:
            newest = max(
                (r.get("filename") or "") for r in results
            ) if results else ""
            sb.table("sync_meta").upsert(
                {
                    "key": "kurashift_obsidian_pick_sync",
                    "value": {
                        "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        "matched": len(results),
                        "newest_file": newest,
                        "ok": True,
                    },
                    "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                },
                on_conflict="key",
            ).execute()
            print(f"# sync_meta kurashift_obsidian_pick_sync matched={len(results)}")
        except Exception as e:
            print(f"# sync_meta soft-fail: {e}", file=sys.stderr)

    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync Obsidian ☆Real_Estate_Pick to kurashift_re_deals")
    parser.add_argument("--apply", action="store_true", help="Apply updates to Supabase")
    parser.add_argument(
        "--skip-drive-import", action="store_true",
        help="Google Drive からローカルへの取込をしない（ローカルを読むだけ）",
    )
    parser.add_argument(
        "--print-paths", action="store_true",
        help="ローカル正本と Drive 取込元の場所（在る/無い）だけ出して終わる",
    )
    args = parser.parse_args(argv)

    if args.print_paths:
        print(f"local: {OBSIDIAN_DIR} ({'exists' if OBSIDIAN_DIR.is_dir() else 'missing'})")
        for d in drive_candidates():
            print(f"drive: {mask_account(d)} ({'exists' if d.is_dir() else 'missing'})")
        return 0

    print(f"# Scanning Obsidian folder: {OBSIDIAN_DIR}")
    results = sync_obsidian_picks(apply=args.apply, drive_import=not args.skip_drive_import)
    print(f"# Matched & synced: {len(results)} deals (apply={args.apply})")
    for r in results:
        print(f"  - [{r['verdict'].upper()}] {r['title']} ({r['filename']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
