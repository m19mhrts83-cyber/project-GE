#!/usr/bin/env python3
"""物件調査レポート（Grok 形式 Markdown）の Mac フォールバック雛形を作る（案1 最小版・補助線）。

目的:
  Grok Bot の枠切れ時や Mac 単体確認用に、物件調査レポートと同じ見出しの Markdown 雛形を作る。
  路線価・ハザード・人口は自動判定せず、すべて「要確認」で出す。完成レポートは Grok Bot が本線。

入力（引数）:
  --address "<所在>"      雛形の所在（番地まで推奨）。--file を渡さない時は必須
  --title "<短名>"        件名の短名（任意。無ければ所在の先頭30文字）
  --price-man <万>        価格（万。任意）
  --url <URL>             物件 URL（任意）
  --out <path>            雛形の保存先（任意。無ければ標準出力）
  --file <path>           既にある Markdown（Grok Bot の出力や手で直した物）。--send と一緒に使い、
                          中身はそのまま送る（上書きしない）
  --send                  scripts/jarvis_grok_report_mail.py --send で報告メールを送る（宛先はそちらの既定）
  --open-chikamap         ProgramCode/alfred_python/rosenka_final.py で全国地価マップを開く（任意・画面が要る）

出力:
  雛形 Markdown（--out のファイル、または標準出力）。--send の時はメール送信スクリプトの結果。

設定（環境変数。すべて任意。型は config/personal.example.env）:
  KURASHIFT_ROSENKA_PYTHON   子スクリプト（rosenka_final.py・jarvis_grok_report_mail.py）を動かす Python。
      無ければ KURASHIFT_PYTHON → $HOME/selenium_env/venv/bin/python → このスクリプトと同じ Python
  KURASHIFT_ROSENKA_SCRIPT   chikamap を開くスクリプト（無ければ ProgramCode/alfred_python/rosenka_final.py）

秘密:
  このスクリプト自身は秘密を読まない。--send の時、メール送信の鍵は子スクリプトが環境変数
  （.env.jarvis_private などの .env 二層を source した物）から読む。値はここで表示もログもしない。

画面:
  雛形を作る・--send は画面もブラウザも使わない（ssh・画面ロック中でも動く）。
  --open-chikamap だけは Selenium で Chrome を開いたまま残し、人が地図を見て数値を手で写す使い方なので、
  画面のあるログインセッションが要る（headless にすると見る人がいないので意味がない。既定のまま画面あり）。

実行例:
  cd <リポの根> && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_kurashift_rosenka_hazard_markdown.py \\
    --address "〇〇県〇〇市〇〇町" --price-man 1000 --title "〇〇 戸建" --out report.md
  python3 scripts/jarvis_kurashift_rosenka_hazard_markdown.py --file report.md --send   # 内部の報告メール

テスト: scripts/tests/test_jarvis_kurashift_rosenka_hazard_markdown.py（通信・ブラウザなし。子スクリプトは差し替え）
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Mapping, Sequence

REPO = Path(__file__).resolve().parents[1]
DEFAULT_ROSENKA = REPO / "ProgramCode" / "alfred_python" / "rosenka_final.py"
MAIL_SCRIPT = "scripts/jarvis_grok_report_mail.py"
NOTE = "jarvis_kurashift_rosenka_hazard_markdown fallback"


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def resolve_python(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    """子スクリプトを動かす Python を決める（環境変数 → $HOME の selenium_env → 同じ Python）。"""
    e = _env(env)
    for name in ("KURASHIFT_ROSENKA_PYTHON", "KURASHIFT_PYTHON"):
        raw = (e.get(name) or "").strip()
        if raw:
            return Path(raw).expanduser()
    venv = (home or Path.home()) / "selenium_env" / "venv" / "bin" / "python"
    if venv.is_file():
        return venv
    return Path(sys.executable)


def resolve_rosenka(env: Mapping[str, str] | None = None) -> Path:
    raw = (_env(env).get("KURASHIFT_ROSENKA_SCRIPT") or "").strip()
    return Path(raw).expanduser() if raw else DEFAULT_ROSENKA


def report_id(now: datetime | None = None) -> str:
    return (now or datetime.now()).strftime("FALLBACK-%Y%m%d-%H%M%S")


def build_markdown(
    *,
    address: str,
    title: str,
    price_man: str | None,
    url: str | None,
    note: str,
    now: datetime | None = None,
) -> str:
    rid = report_id(now)
    pm = price_man or ""
    u = url or ""
    return f"""---
source: grok_bot
bot: 物件調査
report_id: {rid}
fallback: jarvis_mac
note: {note}
---

## 物件
- 所在: {address}
- 価格_万: {pm}
- 土地面積: 要確認
- 建物: 要確認
- 駐車場: 不明
- URL: {u}

## 土地評価
- 方式: 要確認
- 路線価_万円_坪: 要確認
- 倍率:
- 土地積算_万円: 要確認
- 土地値100%_比率: 要確認
- 土地値100%判定: 保留
- 根拠URL: https://www.chikamap.jp/chikamap/Map

## ハザード（重ねるハザードマップ）
- 調査URL: https://disaportal.gsi.go.jp/maps/
- 洪水: 要確認
- 土砂: 要確認
- 高潮: 要確認
- 内水: 要確認
- 評価: 要確認
- 根拠URL: https://disaportal.gsi.go.jp/maps/

## 人口（チャプロ軸）
- 評価: 要確認
- 表: （Grok Bot または手動で更新）

## 総合
- 聞く価値: 保留
- 理由1行: Mac フォールバック雛形。路線/HZ は手動または Grok Bot で上書き
"""


def mail_command(python: Path, path: Path, subject: str) -> list[str]:
    return [str(python), MAIL_SCRIPT, "--file", str(path), "--subject", subject, "--send"]


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="物件調査レポートの Mac フォールバック雛形")
    ap.add_argument("--address", default="", help="所在（番地まで推奨）。--file が無い時は必須")
    ap.add_argument("--title", default="", help="件名短名（未指定なら住所先頭）")
    ap.add_argument("--price-man", default="", help="価格（万）")
    ap.add_argument("--url", default="", help="物件 URL")
    ap.add_argument(
        "--open-chikamap",
        action="store_true",
        help="rosenka_final.py で chikamap を開く（Selenium・ブラウザ残る・画面が要る）",
    )
    ap.add_argument("--out", default="", help="Markdown 保存先（未指定は stdout）")
    ap.add_argument("--send", action="store_true", help="jarvis_grok_report_mail.py --send")
    ap.add_argument("--file", default="", help="--send で送る既存ファイル（中身はそのまま・上書きしない）")
    return ap


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    run=subprocess.run,
) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    address = args.address.strip()
    existing = Path(args.file).expanduser() if args.file else None

    if existing is None and not address:
        ap.error("--address が要る（既存のファイルを送るだけなら --file）")
    if existing is not None and not existing.is_file():
        print(f"❌ --file が見つからない: {existing}", file=sys.stderr)
        return 2

    python = resolve_python(env)

    if existing is not None:
        # 既存ファイルはそのまま使う（以前は雛形で上書きしていた）
        path = existing
        title = args.title.strip() or address[:30] or existing.stem
    else:
        title = args.title.strip() or address[:30]
        note = NOTE
        rosenka = resolve_rosenka(env)
        if args.open_chikamap:
            if rosenka.is_file():
                print(f"# open chikamap via {rosenka.name}", file=sys.stderr)
                run([str(python), str(rosenka), address], check=False)
                note += "; chikamap opened — 数値は手動でテンプレ更新"
            else:
                print(f"⚠️ chikamap 用スクリプトが無い: {rosenka}", file=sys.stderr)

        body = build_markdown(
            address=address,
            title=title,
            price_man=args.price_man or None,
            url=args.url or None,
            note=note,
        )
        path = Path(args.out).expanduser() if args.out else None
        if path:
            path.write_text(body, encoding="utf-8")
            print(f"📎 fallback markdown: {path}")
        else:
            print(body)

    if not args.send:
        return 0

    temp: Path | None = None
    if path is None:
        tf = tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False, encoding="utf-8")
        tf.write(body)
        tf.close()
        temp = path = Path(tf.name)
    try:
        run(mail_command(python, path, f"[Grok調査] {title}"), cwd=str(REPO), check=True)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
