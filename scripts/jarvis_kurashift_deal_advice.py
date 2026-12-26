#!/usr/bin/env python3
"""KURASHIFT: 案件／購入条件向けに神大家ナレッジを検索し、案件の advice_json を付ける。

何をする:
  ナレッジ（WeStudy スクレイプの CSV、無ければ apps/kamiooya-qa-web/data/knowledge.csv）を読み、
  Supabase の canonical の購入条件（kurashift_buy_plan_versions / _criteria）と
  案件（kurashift_re_deals。archived 以外・更新の新しい順に --limit-deals 件）から検索語を作って
  キーワード一致で上位5件を選び、案件の advice_json に入れる。
  案件が0件で --apply の時は、条件向けの助言カードを1件だけ作る。
  AI・外部 API は呼ばない（文字列の一致だけ）。送信・メール・ブラウザ操作はしない。

入力:
  WeStudy スクレイプの CSV（列 body または コメント内容 が40字以上の行。最大6000行）
  なければ knowledge.csv（# で始まる行は飛ばす。最大8000行）
  Supabase: kurashift_buy_plan_versions / kurashift_buy_plan_criteria / kurashift_re_deals（読み取り）

出力:
  --apply: kurashift_re_deals.advice_json と updated_at を更新（0件なら助言カードを1件 insert）
  --dry-run（既定）: 書込なし。表示だけ
  標準出力: 「# knowledge rows=…」「# deal <id先頭8字>… hits=…」、最後に
  「📎 deal_advice: mode=<apply|dry-run> updated=<n>」

必要な設定（値はリポに書かない。見本は config/personal.example.env）:
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY（秘密）
      環境変数に無ければ、秘密の .env（JARVIS_PRIVATE_ENV_FILE、無ければ <リポ>/.env.jarvis_private）から読む。
      環境変数に在る値は上書きしない。値は表示しない。
      --dry-run で鍵が無い時は、ナレッジの件数と条件だけの助言を表示して終わる（Supabase に触れない）。
  KURASHIFT_WESTUDY_TEXT_DIR（任意）WeStudy スクレイプの text フォルダ。無ければ
      $HOME/Library/CloudStorage/GoogleDrive-*/マイドライブ/215_神大家_WeStudyスクレイプ/text
      のうち在るもの（名前順の最初。従来の場所はこれで拾える）。--westudy-dir が最優先。
  KURASHIFT_DEAL_ADVICE_AREAS（任意）購入条件の行から拾う地域語・検索語に足す地域（カンマ区切り）。
      無ければ従来どおりの既定。

終了コード:
  0 正常（ナレッジが空でも WARN を出して 0）
  1 --apply で Supabase の URL・鍵が無い（メッセージを出して止まる）

画面:
  ブラウザ・Selenium・画面ロック解除は使わない（csv と supabase だけ）。ssh や launchd、画面ロック中も同じに動く。

起動例:
  cd <リポ> && ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_deal_advice.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_deal_advice.py --apply
  ~/selenium_env/venv/bin/python scripts/jarvis_kurashift_deal_advice.py --dry-run --westudy-dir /path/to/text
  （supabase が入っていればどの Python でもよい）

呼び出し元:
  scripts/jarvis_kurashift_job_worker.py の job「re_deal_advice」（引数は --apply か --dry-run だけ）。
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

REPO = Path(__file__).resolve().parents[1]
KNOWLEDGE_CSV = REPO / "apps" / "kamiooya-qa-web" / "data" / "knowledge.csv"
WESTUDY_DIR_ENV = "KURASHIFT_WESTUDY_TEXT_DIR"
AREAS_ENV = "KURASHIFT_DEAL_ADVICE_AREAS"
CLOUD_STORAGE_REL = Path("Library/CloudStorage")
GDRIVE_GLOB = "GoogleDrive-*"
WESTUDY_REL = Path("マイドライブ/215_神大家_WeStudyスクレイプ/text")
AREAS_DEFAULT = ("愛知", "岐阜")
SUPABASE_KEYS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
# 融資・購入を優先して読む（容量制限）
WESTUDY_PRIORITY = (
    "最新融資情報",
    "購入・売却",
    "資金調達",
    "オススメ_苦戦エリア",
    "修繕",
)
FINANCE_HINTS = ("融資", "金利", "銀行", "借入", "属性", "審査", "頭金", "戸建", "利回り")


def sb_client() -> Any:
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


def default_westudy_dir(home: Optional[Path] = None) -> Optional[Path]:
    """$HOME/Library/CloudStorage/GoogleDrive-*/<WESTUDY_REL> のうち在る最初のもの（無ければ None）。"""
    root = (home or Path.home()) / CLOUD_STORAGE_REL
    if not root.is_dir():
        return None
    for d in sorted(root.glob(GDRIVE_GLOB)):
        cand = d / WESTUDY_REL
        if cand.is_dir():
            return cand
    return None


def resolve_westudy_dir(
    cli: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> Optional[Path]:
    """WeStudy の text フォルダ: --westudy-dir → KURASHIFT_WESTUDY_TEXT_DIR → GoogleDrive の従来の場所。"""
    env = os.environ if env is None else env
    if cli and cli.strip():
        return Path(cli.strip()).expanduser()
    val = (env.get(WESTUDY_DIR_ENV) or "").strip()
    if val:
        return Path(val).expanduser()
    return default_westudy_dir(home)


def resolve_areas(env: Optional[Mapping[str, str]] = None) -> tuple[str, ...]:
    """地域語: KURASHIFT_DEAL_ADVICE_AREAS（カンマ区切り）→ 既定。"""
    env = os.environ if env is None else env
    words = tuple(w.strip() for w in (env.get(AREAS_ENV) or "").split(",") if w.strip())
    return words or AREAS_DEFAULT


def private_env_file(env: Optional[Mapping[str, str]] = None) -> Path:
    env = os.environ if env is None else env
    val = (env.get("JARVIS_PRIVATE_ENV_FILE") or "").strip()
    if val:
        return Path(val).expanduser()
    return REPO / ".env.jarvis_private"


def parse_env_text(text: str) -> dict[str, str]:
    """KEY=VALUE の行だけ読む（export 付き・引用符付きも可。コメント・空行は飛ばす）。"""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            out[key] = val
    return out


def load_supabase_env(env_file: Optional[Path] = None, env: Optional[dict[str, str]] = None) -> bool:
    """Supabase の URL・鍵が環境変数に無い時だけ、秘密の .env から補う（在る値は上書きしない）。

    戻り値: .env を読んだら True。値は表示しない。
    """
    env = os.environ if env is None else env  # type: ignore[assignment]
    if has_supabase_env(env):
        return False
    path = env_file or private_env_file(env)
    if not path.is_file():
        return False
    try:
        vals = parse_env_text(path.read_text(encoding="utf-8"))
    except OSError:
        return False
    for k in SUPABASE_KEYS:
        if not (env.get(k) or "").strip() and vals.get(k):
            env[k] = vals[k]
    return True


def has_supabase_env(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return all((env.get(k) or "").strip() for k in SUPABASE_KEYS)



def tokenize(q: str) -> list[str]:
    s = q.lower()
    parts = re.split(r"[^0-9a-zA-Zぁ-んァ-ン一-龥]+", s)
    return [p for p in parts if len(p) >= 2]


def load_westudy_rows(text_dir: Optional[Path], limit: int = 6000) -> list[dict[str, str]]:
    if text_dir is None or not text_dir.is_dir():
        return []
    csvs = sorted(text_dir.rglob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    # 優先ファイルを先頭に
    def rank(p: Path) -> tuple[int, float]:
        name = p.name
        for i, key in enumerate(WESTUDY_PRIORITY):
            if key in name or key in str(p.parent):
                return (i, -p.stat().st_mtime)
        return (len(WESTUDY_PRIORITY), -p.stat().st_mtime)

    csvs = sorted(csvs, key=rank)
    rows: list[dict[str, str]] = []
    for path in csvs:
        try:
            with path.open(encoding="utf-8", errors="replace", newline="") as f:
                reader = csv.DictReader(f)
                for r in reader:
                    body = (r.get("body") or r.get("コメント内容") or "").strip()
                    if len(body) < 40:
                        continue
                    rows.append(
                        {
                            "id": r.get("comment_id") or "",
                            "author": r.get("author") or "",
                            "content": body,
                            "topic": r.get("topic_title") or path.stem,
                        }
                    )
                    if len(rows) >= limit:
                        return rows
        except Exception:
            continue
    return rows


def load_knowledge_rows(
    text_dir: Optional[Path], knowledge_csv: Path = KNOWLEDGE_CSV
) -> tuple[list[dict[str, str]], str]:
    """ナレッジ行と出どころ（westudy_scrape / knowledge.csv）を返す。WeStudy を優先。"""
    westudy = load_westudy_rows(text_dir)
    if westudy:
        return westudy, "westudy_scrape"
    if not knowledge_csv.is_file():
        return [], "knowledge.csv"
    text = knowledge_csv.read_text(encoding="utf-8", errors="replace")
    # skip comment lines starting with #
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        return [], "knowledge.csv"
    reader = csv.DictReader(lines)
    rows: list[dict[str, str]] = []
    for r in reader:
        content = (
            r.get("コメント内容")
            or r.get("content")
            or r.get("本文")
            or ""
        )
        if not content.strip():
            continue
        rows.append(
            {
                "id": r.get("コメントID") or r.get("id") or "",
                "author": r.get("投稿者名") or r.get("author") or "",
                "content": content.strip(),
            }
        )
        if len(rows) >= 8000:
            break
    return rows, "knowledge.csv"


def search(rows: list[dict[str, str]], query: str, limit: int = 5) -> list[dict[str, Any]]:
    toks = tokenize(query)
    if not toks:
        return []
    scored: list[tuple[float, dict[str, str]]] = []
    for r in rows:
        c = r["content"]
        cl = c.lower()
        score = 0.0
        for t in toks:
            if t in cl:
                score += 1.0
                if t in FINANCE_HINTS:
                    score += 1.5
        if score <= 0:
            continue
        scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    hits: list[dict[str, Any]] = []
    for score, r in scored[:limit]:
        snippet = r["content"].replace("\n", " ")[:220]
        hits.append(
            {
                "score": round(score, 2),
                "id": r["id"],
                "author": r["author"],
                "snippet": snippet,
            }
        )
    return hits


def build_query_for_deal(
    deal: dict[str, Any], criteria_blob: str, areas: tuple[str, ...] = AREAS_DEFAULT
) -> str:
    parts = [
        deal.get("area") or "",
        deal.get("structure") or "",
        deal.get("title") or "",
        "融資 戸建 利回り",
    ]
    # criteria から短いキーワード
    for line in criteria_blob.splitlines():
        if any(k in line for k in ("利回り", "戸建", "土地値", "融資", *areas)):
            parts.append(line[:40])
    return " ".join(p for p in parts if p)


def base_query(criteria_blob: str, areas: tuple[str, ...] = AREAS_DEFAULT) -> str:
    """条件だけのベース検索語（従来は「戸建 融資 利回り 愛知 岐阜 」＋条件の先頭200字）。"""
    return " ".join(("戸建", "融資", "利回り", *areas)) + " " + criteria_blob[:200]


def make_advice(hits: list[dict[str, Any]], query: str, now_iso: str) -> dict[str, Any]:
    return {
        "summary": hits[0]["snippet"] if hits else "該当ナレッジなし（knowledge.csv 要更新）",
        "query": query[:200],
        "hits": hits,
        "generated_at": now_iso,
        "source": "westudy_scrape_or_knowledge",
    }


def fetch_criteria_blob(sb: Any) -> str:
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
    cr = (
        sb.table("kurashift_buy_plan_criteria")
        .select("raw_text")
        .eq("version_id", vid)
        .execute()
    )
    return "\n".join(r.get("raw_text") or "" for r in (cr.data or []))


def run(
    sb: Any,
    rows: list[dict[str, str]],
    *,
    apply: bool,
    limit_deals: int,
    areas: tuple[str, ...] = AREAS_DEFAULT,
) -> int:
    """案件ごとに助言を作る（apply の時だけ書く）。戻り値は更新件数。"""
    criteria_blob = fetch_criteria_blob(sb)

    # 条件だけのベース助言（deals が空でも残す）
    base_q = base_query(criteria_blob, areas)
    base_hits = search(rows, base_q, limit=5)
    print(f"# base advice hits={len(base_hits)}")
    for h in base_hits[:3]:
        print(f"  - [{h['score']}] {h['snippet'][:80]}")

    deals = (
        sb.table("kurashift_re_deals")
        .select("id, title, area, structure, status, advice_json")
        .neq("status", "archived")
        .order("updated_at", desc=True)
        .limit(limit_deals)
        .execute()
    )

    updated = 0
    for d in deals.data or []:
        q = build_query_for_deal(d, criteria_blob, areas)
        hits = search(rows, q, limit=5) or base_hits
        advice = make_advice(hits, q, datetime.now(timezone.utc).isoformat())
        print(f"# deal {d['id'][:8]}… hits={len(hits)} {(d.get('title') or '')[:40]}")
        if apply:
            sb.table("kurashift_re_deals").update(
                {"advice_json": advice, "updated_at": datetime.now(timezone.utc).isoformat()}
            ).eq("id", d["id"]).execute()
            updated += 1

    # メタとして ops メモにベース助言を残さない。deals が 0 なら基準カードを1件作る
    if apply and not (deals.data or []) and base_hits:
        sb.table("kurashift_re_deals").insert(
            {
                "title": "【助言プレースホルダ】現行購入条件向けナレッジ",
                "status": "info",
                "source": "manual",
                "match_score": 0,
                "summary_json": {"kind": "criteria_advice_seed"},
                "advice_json": make_advice(base_hits, base_q, datetime.now(timezone.utc).isoformat()),
            }
        ).execute()
        updated += 1
        print("# seeded criteria advice deal")
    return updated


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="案件／購入条件向けに神大家ナレッジを検索し advice_json を付与")
    ap.add_argument("--dry-run", action="store_true", help="書込なし（既定）")
    ap.add_argument("--apply", action="store_true", help="案件の advice_json を更新する")
    ap.add_argument("--limit-deals", type=int, default=30)
    ap.add_argument(
        "--westudy-dir",
        default=None,
        help=f"WeStudy スクレイプの text フォルダ（無ければ {WESTUDY_DIR_ENV} → GoogleDrive の従来の場所）",
    )
    args = ap.parse_args(argv)
    if not args.apply:
        args.dry_run = True

    areas = resolve_areas()
    rows, src = load_knowledge_rows(resolve_westudy_dir(args.westudy_dir))
    print(f"# knowledge rows={len(rows)} source={src}")
    if not rows:
        print("# WARN: ナレッジが空。WeStudyスクレイプ CSV または knowledge.csv を確認")

    load_supabase_env()
    if not has_supabase_env() and not args.apply:
        # 鍵なしの dry-run: Supabase に触れず、条件なしのベース助言だけ見せる
        base_hits = search(rows, base_query("", areas), limit=5)
        print("# Supabase の URL・鍵が無いので案件は読まない（dry-run）")
        print(f"# base advice hits={len(base_hits)}")
        print("📎 deal_advice: mode=dry-run updated=0")
        return 0

    updated = run(sb_client(), rows, apply=args.apply, limit_deals=args.limit_deals, areas=areas)
    mode = "apply" if args.apply else "dry-run"
    print(f"📎 deal_advice: mode={mode} updated={updated}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
