#!/usr/bin/env python3
"""運営回答のやり取り（5.やり取り.md）から、買い進め／LP 関連の回を
kurashift_ops_consult_events へ入れる。

何をする:
  1. 運営回答のやり取り md を読む（読むだけ。md は書き換えない）。
  2. 見出し（## / ### / #### で日付入り）ごとに区切り、先頭 1200 字に拾う語が
     1つでもある回だけを、日付・件名・抜粋・当たった語の形にそろえる。
  3. --dry-run でない時だけ jarvis-dashboard の Supabase で、同じ相手フォルダの
     channel=yoritoori の行を消してから入れ直す（何度流しても同じ結果）。

引数:
  --dry-run   読んで件数と先頭8件を表示するだけ（Supabase に触れない・キー不要）
  --file PATH 読む md を直接指定（KURASHIFT_OPS_CONSULT_YORITOORI より優先）

出力:
  標準出力に "# matched events: N" と先頭8件、書いた時は "📎 ops_consult_ingest: inserted=N"。
  終了コード 0=成功 / それ以外=md が無い・Supabase の設定が無い（SystemExit の文言）。

必要な設定（環境変数 → .env.jarvis_private の順。型は config/personal.example.env）:
  KURASHIFT_OPS_CONSULT_YORITOORI   読む md の場所（任意）。無ければ
      JARVIS_ONEDRIVE_ROOT（無ければ $HOME/Library/CloudStorage/OneDrive-個人用）
      の下の従来の相対の場所（RELATIVE_DIR/相手フォルダ/5.やり取り.md）。既定の場所は従来どおり。
      相手フォルダが無く、頭に P を付けた名前（改名後）にある時はそちらを読む
  KURASHIFT_OPS_CONSULT_PARTNER     相手フォルダ名（任意。無ければ従来の既定 PARTNER_DEFAULT）。
      Supabase の partner_folder と source_ref に入る
  KURASHIFT_OPS_CONSULT_EXTRA_KEYWORDS  拾う語の追加（任意・カンマ区切り）。人の名前など
      公開リポに書けない語はここへ置く（以前は講師の名字をコードに直書きしていた）
  JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY  --dry-run でない時だけ必須（値は出さない）

画面: ブラウザも Selenium も使わない（ファイル読みと Supabase API だけ）。
  画面のない Mac・SSH・ロック中でもそのまま動く。書く時だけ supabase パッケージが要る。

実行例:
  cd <リポの根> && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_kurashift_ops_consult_ingest.py --dry-run
  python3 scripts/jarvis_kurashift_ops_consult_ingest.py
  （KURASHIFT Job ワーカーの ops_consult_ingest からも引数なしで呼ばれる）

テスト: scripts/tests/test_kurashift_ops_consult_ingest.py（通信なし、一時フォルダの架空 md だけ）
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402

YORITOORI_ENV = "KURASHIFT_OPS_CONSULT_YORITOORI"
PARTNER_ENV = "KURASHIFT_OPS_CONSULT_PARTNER"
EXTRA_KEYWORDS_ENV = "KURASHIFT_OPS_CONSULT_EXTRA_KEYWORDS"
ONEDRIVE_ROOT_ENV = "JARVIS_ONEDRIVE_ROOT"
ONEDRIVE_REL_DEFAULT = Path("Library/CloudStorage/OneDrive-個人用")
PARTNER_DEFAULT = "809_神大家運営回答"
RELATIVE_DIR = Path("215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談")
MD_NAME = "5.やり取り.md"
KEYWORDS = (
    "買い進め",
    "プランニング",
    "ライフプラン",
    "CF",
    "キャッシュフロー",
    "年次",
    "夢を叶える",
    "STEP3",
    "融資枠",
    "物件購入",
)

Lookup = Callable[[str], str]


def _lookup(env: Mapping[str, str] | None) -> Lookup:
    """env を渡せばそれだけを見る（テスト用）。無ければ環境変数 → .env.jarvis_private。"""
    if env is None:
        return lambda k: (personal_value(k) or "").strip()
    return lambda k: (env.get(k) or "").strip()


def partner_folder(env: Mapping[str, str] | None = None) -> str:
    return _lookup(env)(PARTNER_ENV) or PARTNER_DEFAULT


def yoritoori_path(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    """md の場所: KURASHIFT_OPS_CONSULT_YORITOORI → JARVIS_ONEDRIVE_ROOT/相対 → $HOME の OneDrive/相対。"""
    get = _lookup(env)
    direct = get(YORITOORI_ENV)
    if direct:
        return Path(direct).expanduser()
    root_raw = get(ONEDRIVE_ROOT_ENV)
    root = Path(root_raw).expanduser() if root_raw else (home or Path.home()) / ONEDRIVE_REL_DEFAULT
    partner = partner_folder(env)
    primary = root / RELATIVE_DIR / partner / MD_NAME
    # 相手フォルダは頭に P の付いた名前へ改名済みのことがある（夜の仕分けも両方を見る）。
    # 元の名前に無く P 付きにある時だけそちらを読む。Supabase の partner_folder は元の名前のまま
    renamed = root / RELATIVE_DIR / f"P{partner}" / MD_NAME
    if not primary.is_file() and renamed.is_file():
        return renamed
    return primary


def keywords(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    extra = [x.strip() for x in _lookup(env)(EXTRA_KEYWORDS_ENV).split(",") if x.strip()]
    return KEYWORDS + tuple(k for k in extra if k not in KEYWORDS)


def sb_client() -> Any:
    url = os.environ.get("JARVIS_SUPABASE_URL")
    key = os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY が必要です")
    from supabase import create_client

    return create_client(url, key)


def parse_events(
    text: str,
    *,
    partner: str = PARTNER_DEFAULT,
    kws: tuple[str, ...] = KEYWORDS,
) -> list[dict[str, Any]]:
    # Split by ##〜#### headings common in yoritoori
    parts = re.split(r"(?=^#{2,4}\s+)", text, flags=re.M)
    out: list[dict[str, Any]] = []
    for part in parts:
        if not part.strip():
            continue
        first = part.splitlines()[0] if part.splitlines() else ""
        dm = re.search(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", first)
        if not dm:
            continue
        y, m, d = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
        body = part[:1200]
        tags = [k for k in kws if k in body]
        if not tags:
            continue
        # subject = first non-empty line after heading or heading itself
        lines = [ln.strip() for ln in part.splitlines() if ln.strip()]
        subject = lines[1][:120] if len(lines) > 1 else lines[0][:120]
        snippet = "\n".join(lines[1:8])[:400]
        out.append(
            {
                "occurred_at": datetime(y, m, d, 12, 0, tzinfo=timezone.utc).isoformat(),
                "channel": "yoritoori",
                "partner_folder": partner,
                "subject": subject,
                "snippet": snippet,
                "tags": tags,
                "source_ref": f"{partner}/{MD_NAME}#{y:04d}-{m:02d}-{d:02d}",
                "metadata": {"heading": first[:200]},
            }
        )
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="運営回答のやり取り → kurashift_ops_consult_events")
    ap.add_argument("--dry-run", action="store_true", help="件数を見るだけ（Supabase に触れない）")
    ap.add_argument("--file", help=f"読む md（{YORITOORI_ENV} より優先）")
    args = ap.parse_args(argv)
    path = Path(args.file).expanduser() if args.file else yoritoori_path()
    if not path.is_file():
        raise SystemExit(f"missing {path}")
    partner = partner_folder()
    text = path.read_text(encoding="utf-8", errors="replace")
    events = parse_events(text, partner=partner, kws=keywords())
    print(f"# matched events: {len(events)}")
    for e in events[:8]:
        print(f"  - {e['occurred_at'][:10]} tags={e['tags']} {e['subject'][:60]}")
    if args.dry_run:
        return 0
    sb = sb_client()
    # Idempotent-ish: delete prior yoritoori imports for this partner then insert
    sb.table("kurashift_ops_consult_events").delete().eq("channel", "yoritoori").eq(
        "partner_folder", partner
    ).execute()
    for i in range(0, len(events), 100):
        sb.table("kurashift_ops_consult_events").insert(events[i : i + 100]).execute()
    print(f"📎 ops_consult_ingest: inserted={len(events)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
