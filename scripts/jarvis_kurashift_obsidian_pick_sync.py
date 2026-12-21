#!/usr/bin/env python3
"""KURASHIFT — Obsidian ☆Real_Estate_Pick (S3需給三次・ペルソナ) 成果物を
Supabase kurashift_re_deals に同期・投影するスクリプト。

対象:
  ~/Documents/500_Obsidian_r1/01_Journaling/☆Real_Estate_Pick/*_S3.md

実行例:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  /Users/matsunomasaharu2/selenium_env/venv/bin/python scripts/jarvis_kurashift_obsidian_pick_sync.py
  /Users/matsunomasaharu2/selenium_env/venv/bin/python scripts/jarvis_kurashift_obsidian_pick_sync.py --apply
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import shutil
import subprocess
import yaml

from jarvis_cloud_file import copy_cloud

REPO = Path(__file__).resolve().parents[1]
OBSIDIAN_DIR = Path("/Users/matsunomasaharu2/Documents/500_Obsidian_r1/01_Journaling/☆Real_Estate_Pick")


def import_from_google_drive() -> list[Path]:
    """Google Drive 上の ☆Real_Estate_Pick からローカル正本に新規/更新ファイルを自動インポート"""
    drive_candidates = [
        Path.home() / "Library/CloudStorage/GoogleDrive-admin@livingsupport-matsu.co.jp/マイドライブ/500_Obsidian_r1/01_Journaling/☆Real_Estate_Pick",
        Path.home() / "Library/CloudStorage/GoogleDrive-admin@livingsupport-matsu.co.jp/マイドライブ/999_Obsidian_旧退避_202608/01_Journaling/☆Real_Estate_Pick",
    ]
    imported: list[Path] = []
    OBSIDIAN_DIR.mkdir(parents=True, exist_ok=True)

    for d_dir in drive_candidates:
        if not d_dir.exists():
            continue
        for src in d_dir.glob("*_S3.md"):
            if "旧" in src.name:
                continue
            dst = OBSIDIAN_DIR / src.name
            should_copy = False
            reason = ""
            if not dst.exists():
                should_copy = True
                reason = "missing"
            else:
                dst_size = dst.stat().st_size
                src_size = src.stat().st_size
                # 空スタブ（0byte / frontmatter無し）は mtime が新しくても Drive 本文で上書き
                local_empty = dst_size == 0
                if not local_empty and dst_size < 200:
                    try:
                        head = dst.read_text(encoding="utf-8", errors="replace")[:80]
                        local_empty = not head.lstrip().startswith("---")
                    except OSError:
                        local_empty = True
                if local_empty and src_size > dst_size:
                    should_copy = True
                    reason = "empty-stub override"
                elif src.stat().st_mtime > dst.stat().st_mtime + 2:
                    should_copy = True
                    reason = "newer"

            if should_copy:
                # Drive 未ダウンロード（EDEADLK）は次回に回す。1 件で同期全体を落とさない
                if not copy_cloud(src, dst):
                    continue
                imported.append(dst)
                print(f"# Imported from Drive to Local ({reason}): {src.name}")
                retag_py = REPO / "scripts" / "jarvis_obsidian_ogd_retag.py"
                if retag_py.exists():
                    try:
                        rel_path = f"01_Journaling/☆Real_Estate_Pick/{src.name}"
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
    h_m = re.search(r"## ヒアリング確認リスト\n+(.*?)(?=\n##|\Z)", body, re.DOTALL)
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
        "obsidian_path": f"01_Journaling/☆Real_Estate_Pick/{path.name}",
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


def find_matching_deal(sb: Any, s3_data: dict[str, Any]) -> dict[str, Any] | None:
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
    res = sb.table("kurashift_re_deals").select("*").in_("status", ["info", "viewing", "offer", "passed"]).execute()
    deals = res.data or []
    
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

    if best_score >= 1.0:
        return best_deal
    return None


def sync_obsidian_picks(apply: bool = False) -> list[dict[str, Any]]:
    # Google Drive 側の新規・更新ファイルをまずローカル正本へ自動インポート
    import_from_google_drive()

    sb = sb_client()
    md_files = sorted(OBSIDIAN_DIR.glob("*_S3.md"))
    
    results = []
    for p in md_files:
        if "旧" in p.name:
            continue
        data = parse_s3_file(p)
        if not data:
            continue
        
        deal = find_matching_deal(sb, data)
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
        if deal.get("inquiry_status") == "awaiting_grok":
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync Obsidian ☆Real_Estate_Pick to kurashift_re_deals")
    parser.add_argument("--apply", action="store_true", help="Apply updates to Supabase")
    args = parser.parse_args()

    print(f"# Scanning Obsidian folder: {OBSIDIAN_DIR}")
    results = sync_obsidian_picks(apply=args.apply)
    print(f"# Matched & synced: {len(results)} deals (apply={args.apply})")
    for r in results:
        print(f"  - [{r['verdict'].upper()}] {r['title']} ({r['filename']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
