#!/usr/bin/env python3
"""融資アプローチ先 YAML → jarvis-dashboard Supabase + 神大家Q&A／セミナー／OneDrive から intel 補完。

何をする:
  1. アプローチ先の YAML（既定 config/kurashift_lenders_approach.yaml）を読み、
     kurashift_lenders に upsert する。
  2. 銀行ごとに材料を集めて kurashift_lender_intel に入れ直す（自動で入れた分だけ消して入れ直す。
     source_kind=manual の手入力は消さない）。材料は
       - YAML の notes
       - セミナー文字起こし（リポ内 dx_kyouyuu/05_knowledge/神大家動画/ の2本）
       - OneDrive の融資フォルダのファイル名（中身は読まない）
       - --with-kamiooya の時だけ神大家 Q&A の comments を検索（読むだけ）

入力:
  - YAML（--yaml で変えられる）
  - セミナーの md（無ければ飛ばす）
  - OneDrive の融資フォルダ（無ければ飛ばす。場所は下の設定）

出力:
  - --apply: jarvis-dashboard の Supabase に書く（upsert・自動 intel の削除と挿入）
  - --dry-run: 何も書かず、件数と先頭数件を標準出力に出すだけ。JARVIS_SUPABASE_* が無くても動く
    （--with-kamiooya を付けると神大家 Q&A を読みに行く。読むだけで書かない）

必要な設定（環境変数。値は出さない。型は config/personal.example.env）:
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY   --apply の時だけ必須
  SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY                  --with-kamiooya の時（神大家 Q&A）。
      無ければ KURASHIFT_LENDERS_KAMIOOYA_ENV の .env → リポ内のチャットボット scripts/.env →
      OneDrive 側の同じ .env の順に、この2つだけ読む
  KURASHIFT_LENDERS_FINANCE_DIR   OneDrive の融資フォルダ（任意）。無ければ
      JARVIS_ONEDRIVE_ROOT（無ければ $HOME/Library/CloudStorage/OneDrive-個人用）/
      YAML の source_xlsx が置かれたフォルダ
  KURASHIFT_LENDERS_KAMIOOYA_ENV  神大家 Q&A の鍵を読む .env の場所（任意）

画面: ブラウザも Selenium も使わない（HTTP で Supabase の REST を呼ぶだけ）。PyYAML が要る。

実行例:
  cd <リポの根> && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_kurashift_lenders_sync.py --dry-run
  python3 scripts/jarvis_kurashift_lenders_sync.py --apply
  python3 scripts/jarvis_kurashift_lenders_sync.py --apply --with-kamiooya

テスト: scripts/tests/test_kurashift_lenders_sync.py（通信は偽物）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any, Mapping

import urllib.error
import urllib.request

REPO = Path(__file__).resolve().parents[1]
YAML_PATH = REPO / "config" / "kurashift_lenders_approach.yaml"
SEMINAR_FILES = [
    REPO
    / "dx_kyouyuu/05_knowledge/神大家動画/基礎講座 STEP3/STEP3-2 金融機関情報（2025／7時点の全国融資情報とりまとめ）part2.md",
    REPO
    / "dx_kyouyuu/05_knowledge/神大家動画/実践動画【融資戦略編】～各地域特集～/【実践】東海地域 4県の融資情報.md",
]
SOURCE_XLSX_LABEL = "★金融機関一覧(アプローチ先まとめ).xlsx"
FINANCE_DIR_ENV = "KURASHIFT_LENDERS_FINANCE_DIR"
ONEDRIVE_ROOT_ENV = "JARVIS_ONEDRIVE_ROOT"
KAMIOOYA_ENV_FILE_ENV = "KURASHIFT_LENDERS_KAMIOOYA_ENV"
# リポ内・OneDrive 内で共通の、チャットボットの scripts/.env までの相対パス
_KAMIOOYA_ENV_REL = (
    "C1_cursor/1c_神・大家さん倶楽部_AI推進/神・大家さん倶楽部情報Q&Aチャットボット/scripts/.env"
)
_KAMIOOYA_KEYS = ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY")


def _onedrive_root(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    raw = (env.get(ONEDRIVE_ROOT_ENV) or "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / "Library" / "CloudStorage" / "OneDrive-個人用"


def finance_dir(data: Mapping[str, Any], env: Mapping[str, str] | None = None) -> Path | None:
    """OneDrive の融資フォルダ: KURASHIFT_LENDERS_FINANCE_DIR → OneDrive の根 / source_xlsx のフォルダ。"""
    env = os.environ if env is None else env
    raw = (env.get(FINANCE_DIR_ENV) or "").strip()
    if raw:
        return Path(raw).expanduser()
    src = str(data.get("source_xlsx") or "").strip()
    if not src:
        return None
    parent = Path(src).parent
    if str(parent) in ("", "."):
        return None
    return _onedrive_root(env) / parent


def kamiooya_env_candidates(env: Mapping[str, str] | None = None) -> list[Path]:
    env = os.environ if env is None else env
    out: list[Path] = []
    raw = (env.get(KAMIOOYA_ENV_FILE_ENV) or "").strip()
    if raw:
        out.append(Path(raw).expanduser())
    out.append(REPO / "215_kamiooya" / _KAMIOOYA_ENV_REL)
    out.append(_onedrive_root(env) / "215_神・大家さん倶楽部" / _KAMIOOYA_ENV_REL)
    return out


def _load_kamiooya_env(candidates: list[Path] | None = None) -> Path | None:
    """SUPABASE_* が無いときチャットボット scripts/.env を読む（値は出さない）。読んだファイルを返す。"""
    if (os.environ.get("SUPABASE_URL") or "").strip():
        return None
    for path in candidates if candidates is not None else kamiooya_env_candidates():
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k.startswith("export "):
                k = k[len("export ") :].strip()
            if k in _KAMIOOYA_KEYS and not (os.environ.get(k) or "").strip():
                os.environ[k] = v.strip().strip('"').strip("'")
        return path
    return None


def _load_yaml(path: Path | None = None) -> dict[str, Any]:
    import yaml  # type: ignore

    return yaml.safe_load((path or YAML_PATH).read_text(encoding="utf-8")) or {}


def _sb_url_key(*, jarvis: bool) -> tuple[str, str]:
    if jarvis:
        url = (os.environ.get("JARVIS_SUPABASE_URL") or "").rstrip("/")
        key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        label = "JARVIS_SUPABASE_*"
    else:
        url = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
        key = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        label = "SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY (kamiooya-qa)"
    if not url or not key:
        raise SystemExit(f"{label} 未設定")
    return url, key


def _req(
    method: str,
    url: str,
    key: str,
    path: str,
    body: Any | None = None,
    *,
    prefer: str | None = None,
) -> Any:
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(f"{url}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", "replace")[:500]
        raise SystemExit(f"HTTP {e.code} {path}: {err}") from e


def _display_name(name: str, category: str) -> str:
    if category == "shinkin" and not name.endswith("信用金庫") and "信用" not in name:
        return f"{name}信用金庫"
    return name


def _slug(name: str, code: str | None) -> str:
    if code:
        cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", str(code).lower())
        if cleaned:
            return cleaned[:48]
    # Prefer stable ascii id from hash of name (Japanese-safe for HTTP)
    digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]
    base = re.sub(r"[^a-zA-Z0-9]", "", name)[:16].lower() or "lender"
    return f"{base}_{digest}"[:48]


def _approach(L: Mapping[str, Any]) -> str:
    approach = L.get("approach") or "yes"
    if approach == "yes" and "後回し" in (L.get("notes") or ""):
        approach = "deferred"
    return approach


def _region_tags(L: Mapping[str, Any]) -> list[str]:
    tags = L.get("region_tags")
    if isinstance(tags, list) and tags:
        return list(tags)
    name = L["name"]
    if L.get("category") in ("shinkin", "shinkumi") or "名古屋" in name or "あいち" in name:
        return ["tokai"]
    return []


def build_lender_rows(raw: list[dict[str, Any]], *, today: date | None = None) -> list[dict[str, Any]]:
    """YAML の lenders → kurashift_lenders の行（通信なし）。"""
    today = today or date.today()
    payload = []
    for L in raw:
        category = L.get("category") or "bank"
        payload.append(
            {
                "id": _slug(L["name"], L.get("code")),
                "code": L.get("code"),
                "name": L["name"],
                "display_name": _display_name(L["name"], category),
                "category": category,
                "approach": _approach(L),
                "case_report": bool(L.get("case_report")),
                "matsuno_notes": L.get("notes"),
                "store_page_label": L.get("store_page_label"),
                "region_tags": _region_tags(L),
                "active": True,
                "source_xlsx": SOURCE_XLSX_LABEL,
                "updated_at": today.isoformat() + "T00:00:00+09:00",
            }
        )
    return payload


def upsert_lenders(rows: list[dict[str, Any]], *, dry_run: bool) -> list[dict[str, Any]]:
    payload = build_lender_rows(rows)
    if dry_run:
        print(json.dumps({"dry_run_lenders": len(payload), "sample": payload[:3]}, ensure_ascii=False, indent=2))
        return payload
    url, key = _sb_url_key(jarvis=True)
    _req(
        "POST",
        url,
        key,
        "/rest/v1/kurashift_lenders?on_conflict=id",
        payload,
        prefer="resolution=merge-duplicates,return=minimal",
    )
    print(f"# upserted lenders: {len(payload)}")
    return payload


def _seminar_snippets(name: str, files: list[Path] | None = None) -> list[dict[str, str]]:
    out = []
    short = re.sub(r"(銀行|信用金庫|信用組合)$", "", name)
    for path in SEMINAR_FILES if files is None else files:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if short not in text and name not in text:
            continue
        # grab nearby lines
        lines = text.splitlines()
        hits = []
        for i, line in enumerate(lines):
            if short in line or name in line:
                chunk = "\n".join(lines[max(0, i - 1) : i + 4]).strip()
                hits.append(chunk[:800])
        if hits:
            out.append(
                {
                    "source_kind": "seminar",
                    "source_ref": _rel_ref(path),
                    "summary": hits[0][:500],
                    "source_excerpt": hits[0],
                }
            )
    return out


def _rel_ref(path: Path) -> str:
    try:
        return str(path.relative_to(REPO))
    except ValueError:
        return path.name


def _onedrive_file_refs(name: str, folder: Path | None) -> list[dict[str, str]]:
    if folder is None or not folder.is_dir():
        return []
    short = re.sub(r"(銀行|信用金庫|信用組合)$", "", name)
    refs = []
    for p in sorted(folder.rglob("*")):
        if not p.is_file():
            continue
        if short in p.name or name in p.name:
            refs.append(
                {
                    "source_kind": "onedrive",
                    "source_ref": str(p),
                    "summary": f"フォルダ内ファイル: {p.name}",
                    "source_excerpt": p.name,
                }
            )
    # also generic PDFs as catalog refs once per sync via special lender? skip
    return refs[:5]


def _kamiooya_search(name: str, limit: int = 5) -> list[dict[str, str]]:
    from urllib.parse import quote

    url, key = _sb_url_key(jarvis=False)
    short = re.sub(r"(銀行|信用金庫|信用組合)$", "", name)
    path = (
        "/rest/v1/comments?select=comment_id,author_name,posted_at,content,forum_category"
        f"&content=ilike.*{quote(short)}*"
        "&or=(is_deleted.is.null,is_deleted.eq.false)"
        f"&order=posted_at.desc&limit={limit}"
    )
    try:
        rows = _req("GET", url, key, path) or []
    except SystemExit as e:
        print(f"# kamiooya skip {name}: {e}", file=sys.stderr)
        return []
    out = []
    for r in rows:
        content = (r.get("content") or "").strip()
        if len(content) < 40:
            continue
        out.append(
            {
                "source_kind": "kamiooya_qa",
                "source_ref": f"comments:{r.get('comment_id')}",
                "summary": content[:280].replace("\n", " "),
                "source_excerpt": content[:900],
            }
        )
    return out


def upsert_intel(
    lenders: list[dict[str, Any]],
    *,
    dry_run: bool,
    with_kamiooya: bool,
    finance_folder: Path | None = None,
) -> int:
    # clear auto-sourced intel for re-sync (keep manual)
    if not dry_run:
        url, key = _sb_url_key(jarvis=True)
        # delete non-manual for these lenders
        for L in lenders:
            lid = L["id"]
            path = (
                f"/rest/v1/kurashift_lender_intel?lender_id=eq.{lid}"
                "&source_kind=in.(seminar,kamiooya_qa,onedrive,xlsx)"
            )
            _req("DELETE", url, key, path)

    count = 0
    batch: list[dict[str, Any]] = []
    for L in lenders:
        lid = L["id"]
        name = L.get("display_name") or L["name"]
        # xlsx notes as intel
        if L.get("matsuno_notes"):
            batch.append(
                {
                    "lender_id": lid,
                    "kind": None,
                    "summary": L["matsuno_notes"],
                    "source_kind": "xlsx",
                    "source_ref": SOURCE_XLSX_LABEL,
                }
            )
        for snip in _seminar_snippets(name) + _seminar_snippets(L["name"]):
            batch.append({"lender_id": lid, **snip})
        for ref in _onedrive_file_refs(name, finance_folder):
            batch.append({"lender_id": lid, **ref})
        if with_kamiooya:
            try:
                for k in _kamiooya_search(name):
                    batch.append({"lender_id": lid, **k})
            except SystemExit as e:
                print(f"# kamiooya disabled: {e}", file=sys.stderr)
                with_kamiooya = False

    # normalize rows
    clean = []
    for b in batch:
        row = {
            "lender_id": b["lender_id"],
            "kind": b.get("kind"),
            "income_requirement": b.get("income_requirement"),
            "specialty": b.get("specialty"),
            "rate_notes": b.get("rate_notes"),
            "full_loan_notes": b.get("full_loan_notes"),
            "partner_realtors": b.get("partner_realtors"),
            "summary": b.get("summary") or "",
            "source_kind": b.get("source_kind") or "manual",
            "source_ref": b.get("source_ref"),
            "source_excerpt": b.get("source_excerpt"),
            "observed_on": date.today().isoformat(),
            "payload": {},
        }
        clean.append(row)
        count += 1

    if dry_run:
        print(json.dumps({"dry_run_intel": count, "sample": clean[:2]}, ensure_ascii=False, indent=2))
        return count
    # chunk insert
    for i in range(0, len(clean), 50):
        chunk = clean[i : i + 50]
        if not chunk:
            continue
        _req("POST", url, key, "/rest/v1/kurashift_lender_intel", chunk, prefer="return=minimal")
    print(f"# inserted intel rows: {count}")
    return count


def intel_targets(lender_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """upsert する行から intel に要る項目だけ取り出す（id は upsert と同じ）。"""
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "display_name": r["display_name"],
            "matsuno_notes": r["matsuno_notes"],
            "approach": r["approach"],
        }
        for r in lender_rows
    ]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="融資アプローチ先 YAML を jarvis-dashboard に同期し、材料（intel）を補完する")
    p.add_argument("--dry-run", action="store_true", help="書かずに件数と先頭数件を表示（JARVIS 鍵は不要）")
    p.add_argument("--apply", action="store_true", help="Supabase に書く")
    p.add_argument("--with-kamiooya", action="store_true", help="神大家 comments を検索して補完（読むだけ）")
    p.add_argument("--yaml", type=Path, default=None, help=f"アプローチ先 YAML（既定 {YAML_PATH.relative_to(REPO)}）")
    args = p.parse_args(argv)
    if args.dry_run == args.apply:
        print("ERROR: --dry-run か --apply のどちらか一方を付ける", file=sys.stderr)
        return 2
    if args.with_kamiooya:
        _load_kamiooya_env()
    data = _load_yaml(args.yaml)
    raw = list(data.get("lenders") or [])
    folder = finance_dir(data)
    if args.dry_run:
        state = "あり" if folder and folder.is_dir() else "なし（飛ばす）"
        print(f"# 融資フォルダ: {state}", file=sys.stderr)
    rows = upsert_lenders(raw, dry_run=args.dry_run)
    upsert_intel(
        intel_targets(rows),
        dry_run=args.dry_run,
        with_kamiooya=args.with_kamiooya,
        finance_folder=folder,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
