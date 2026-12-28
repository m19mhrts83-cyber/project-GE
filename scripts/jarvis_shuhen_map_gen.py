#!/usr/bin/env python3
"""周辺マップ作成職人（S10）連携 — 地図素材＆Canva組立シート自動生成 CLI.

何をする物か
------------
物件名と住所（または Grok Bot「周辺マップ作成職人」が出したカード）から、次の物を1つのフォルダに作る。
- 01_クリーン地図_A4横.png／02_ピン位置合わせ用ガイド_A4横.png／03_Canva組立シート.md／result.json
- 00_編集用/（文字を後から直せる map.svg・map.pptx など）
地図・位置・徒歩は OpenStreetMap（shuhen_osm_map.py）。Google Maps の鍵は使わない。
画面（ブラウザ・Canva）は操作しない。Canva での仕上げは人が行う。

使い方（物件名・住所・施設名は架空の例）
----------------------------------------
  PY=~/selenium_env/venv/bin/python   # 下の「前提」が入った Python なら何でもよい
  # 1. 完全自動（claude が施設を選ぶ → OpenStreetMap で位置・徒歩・地図）
  $PY scripts/jarvis_shuhen_map_gen.py --property "見本ハイツ" --address "見本県見本市見本町1丁目1番地1"

  # 2. 施設名を指定（claude は使わない）。--blurbs は施設と同じ順。空の所は決まり文句になる
  $PY scripts/jarvis_shuhen_map_gen.py --property "見本ハイツ" --address "見本県見本市見本町1丁目1番地1" \\
    --facilities "見本駅,見本スーパー" --blurbs "通勤に便利な駅です|毎日の買い物に"

  # 3. YAML/JSON のカードから（Grok Bot のカードをそのまま渡す。キーは property_name・address・facilities[].name）
  $PY scripts/jarvis_shuhen_map_gen.py --card card.yaml

- 出力先は --out のフォルダ。無ければ「下の設定の置き場/<物件名>_<日付>」。同じ名前のファイルは上書きする
- 物件名・住所はカードの値が --property・--address より優先。施設は --facilities がカードより優先
- 終了コード: 0 成功／1 物件名・住所・カード・出力先の不足。住所が見つからない等は例外で止まる

前提
----
- Python に pillow・osmium・python-pptx・pyyaml（すべて無料）
- 地域の地図データ（.osm.pbf）。取り方は scripts/shuhen_osm_map.py の先頭。既定は中部なので、他の地域は
  その地域のデータを取り SHUHEN_OSM_PBF で指す
- 住所と、地図データに無い施設の名前は、国土地理院・Nominatim へ問い合わせる（ネットが要る）
- 使い方1の時だけ、定額ログイン済みの claude CLI（従量課金の API 鍵は使わない）

設定（すべて任意。見本は config/jarvis_shuhen_map_gen.example.env）
------------------------------------------------------------------
環境変数、無ければ .env.jarvis_private から同じ名前だけを読む。秘密の値は使わない。
- SHUHEN_MAP_OUT_DIR    出力の置き場。無ければ JARVIS_ONEDRIVE_ROOT（それも無ければ $HOME の OneDrive-個人用）の
                        下の従来の「生成マップ」。OneDrive が無い Mac では、これか --out を必ず指定する
- JARVIS_ONEDRIVE_ROOT  OneDrive の同期フォルダの根（他のスクリプトと共用）
- SHUHEN_OSM_PBF・SHUHEN_OSM_CACHE・SHUHEN_FONT   地図データ・キャッシュ・日本語フォント（shuhen_osm_map.py が使う）
- SHUHEN_CLAUDE_MODEL   施設を選ぶ時のモデル（shuhen_auto_pipeline.py が使う）

呼び出し元: 人・エージェントが手で動かすだけ（2026-12-28 時点で launchd・他のスクリプトからの呼び出しは無い）。
テスト: python -m unittest scripts/tests/test_jarvis_shuhen_map_gen.py（ネット・claude・地図データなし）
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from jarvis_personal_config import personal_value  # noqa: E402

DEFAULT_ONEDRIVE_NAME = "OneDrive-個人用"
OUT_REL = Path("215_神・大家さん倶楽部/C1_cursor/1c_神・大家さん倶楽部_AI推進/AI×周辺MAP/生成マップ")
# 地図・施設選定のモジュールが環境変数から読む設定（.env.jarvis_private に書いてあれば渡す）
PATH_SETTINGS = ("SHUHEN_OSM_PBF", "SHUHEN_OSM_CACHE", "SHUHEN_FONT")
TEXT_SETTINGS = ("SHUHEN_CLAUDE_MODEL",)


def setting(key: str) -> str:
    """環境変数 → .env.jarvis_private → 空。"""
    return personal_value(key).strip()


def load_pipeline() -> Any:
    """設定を環境変数へ渡してから地図のモジュールを読む（読み込み時に設定を見るので、この順にする）。"""
    for key in PATH_SETTINGS + TEXT_SETTINGS:
        value = setting(key)
        if value:
            os.environ[key] = str(Path(value).expanduser()) if key in PATH_SETTINGS else value
    import shuhen_auto_pipeline

    return shuhen_auto_pipeline


def default_out_base() -> Path:
    """--out が無い時の置き場。OneDrive が無い Mac で、偽の同期フォルダを作らないよう先に止める。"""
    raw = setting("SHUHEN_MAP_OUT_DIR")
    if raw:
        return Path(raw).expanduser()
    root_raw = setting("JARVIS_ONEDRIVE_ROOT")
    root = Path(root_raw).expanduser() if root_raw else (
        Path.home() / "Library" / "CloudStorage" / DEFAULT_ONEDRIVE_NAME
    )
    if not root.is_dir():
        raise FileNotFoundError(
            "出力の置き場がありません。--out か、設定 SHUHEN_MAP_OUT_DIR・JARVIS_ONEDRIVE_ROOT で指定してください。"
        )
    return root / OUT_REL


def parse_card(text: str) -> dict[str, Any]:
    """カード（YAML/JSON。```yaml の囲みがあってもよい）→ property_name・address・facilities（名前の列）。"""
    fenced = re.search(r"```[A-Za-z]*[ \t]*\n(.*?)```", text, re.S)
    body = fenced.group(1) if fenced else text
    data: Any = None
    try:
        import yaml

        data = yaml.safe_load(body)
    except Exception:
        data = None  # PyYAML が無い・前後に文章がある・全角コロンのカードは、下の行ごとの読み取りで拾う
    if isinstance(data, dict) and (data.get("property_name") or data.get("address")):
        names = []
        for row in data.get("facilities") or []:
            name = row.get("name") if isinstance(row, dict) else row
            if name and str(name).strip():
                names.append(str(name).strip())
        return {
            "property_name": str(data.get("property_name") or "").strip(),
            "address": str(data.get("address") or "").strip(),
            "facilities": names,
        }

    def values(pattern: str) -> list[str]:
        found = re.findall(pattern + r"[ \t]*[:：][ \t]*[\"']?([^\"'\n]+)", body)
        return [v.strip() for v in found if v.strip()]

    return {
        "property_name": (values("property_name") or [""])[0],
        "address": (values("address") or [""])[0],
        "facilities": values(r"-[ \t]*name"),
    }


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/*?:"<>| \t]', "_", name).strip("_")


def build_canva_markdown(
    property_name: str,
    address: str,
    target: str,
    property_pin: dict[str, Any],
    facilities: list[dict[str, Any]],
    job_id: str,
) -> str:
    today = datetime.date.today().strftime("%Y-%m-%d")

    # Access 候補
    access_rows = []
    pin_rows = []
    for i, f in enumerate(facilities, 1):
        name = f.get("name") or f.get("resolvedName") or "施設"
        walk = f.get("walk_min_approx")
        if walk is not None:
            # 端数切り上げ整数分（80m=1分不動産公取規約）
            import math
            walk_int = math.ceil(walk)
            walk_str = f"約{walk_int}分"
        else:
            walk_str = "徒歩圏内"
        cat = f.get("category") or "生活"
        blurb = f.get("blurb") or f.get("why") or f"{name}まで徒歩すぐ。毎日の生活に便利です。"
        
        access_rows.append(f"| {i} | {name} | {walk_str} | {cat} |")
        pin_rows.append(f"| {i} | {name} | {walk_str} | {cat} | {blurb} |")

    access_table = "\n".join(access_rows)
    pin_table = "\n".join(pin_rows)

    return f"""# Canva組立シート — {property_name} 周辺MAP

- 作成日: {today}
- 対象物件: {property_name}
- 住所: {address}
- 想定ターゲット: {target or "単身〜実需（スマート通勤・生活利便重視）"}
- ジョブID: `{job_id}`

---

## 1. タイトル ＆ エリア一言（Canva貼付用）

**タイトル**: {property_name} 周辺MAP  
**エリア一言**: 主要駅・生活インフラが徒歩圏内に充実した生活至便な立地。平日はスマート通勤、休日は街の散策を楽しめる環境です。

---

## 2. Access一覧（左欄掲載用）

| # | 施設・駅名 | 徒歩目安 | 分類 |
|---|---|---|---|
{access_table}

---

## 3. 地図ピン ＆ 吹き出しコメント（地図上配置用・最大8件）

| # | 施設名 | 徒歩 | 分類 | 吹き出し文言（誇大表現なし・30文字前後） |
|---|---|---|---|---|
{pin_table}

---

## 4. 人物コメント（いらすとや風・1〜2点）

- **人物A（平日・通勤・買い物）**: 「仕事帰りにスーパーに寄れて、毎日のお買い物もラクラクです♪」
- **人物B（休日・カフェ・散策）**: 「お休みの日は近所をお散歩したり、お気に入りのカフェで過ごしています！」

---

## 5. Canva作成クイックガイド（5分〜10分で仕上げ）

1. **Canva（無料版OK）** で「A4横」（幅 297mm × 高さ 210mm）を新規作成。
2. 同フォルダの **`01_クリーン地図_A4横.png`** をアップロードし、紙面いっぱいに配置して「ロック」。
3. 同フォルダの **`02_ピン位置合わせ用ガイド_A4横.png`** を同じ位置・サイズで重ね、**透明度40%** に設定。
4. ガイドに見えるピンの真上に、Canvaの「素材」からロケーションピンを配置（自宅位置は赤い家アイコン）。
5. 各ピンの横に白地のピル型ラベルで店名を配置。
6. 上記「3. 吹き出しコメント」をコピペして小さな吹き出し（薄クリーム色）を配置。
7. ピンの配置が終わったら、ガイド地図（`02`）を削除。
8. 左側に「Access一覧」、上部に「エリア一言」、余白に「人物イラスト」を置いてPDF出力！
"""


def generate_map(
    property_name: str,
    address: str,
    target: str = "",
    custom_facilities: list[str] | None = None,
    custom_blurbs: list[str] | None = None,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    # 置き場の不足は、時間のかかる処理の前に知らせる
    date_str = datetime.date.today().strftime("%Y%m%d")
    target_dir = out_dir or (default_out_base() / f"{_safe_name(property_name)}_{date_str}")
    sap = load_pipeline()
    # 2026-12-02: 地図・位置・徒歩は OpenStreetMap（shuhen_osm_map.py）。Google Maps キーは使わない。
    print(f"# 開始: {property_name} ({address})")

    # 物件ジオコード
    prop_geo = sap.geocode(address)
    if not prop_geo:
        raise RuntimeError(f"住所のジオコードに失敗しました: {address}")

    prop_pin = {
        "id": "property",
        "name": property_name,
        "category": "自宅",
        "lat": prop_geo["lat"],
        "lng": prop_geo["lng"],
        "ok": True,
        "isProperty": True,
    }

    facilities = []
    job_id = "job_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    if custom_facilities:
        print(f"# 指定された施設 {len(custom_facilities)} 件をジオコード中...")
        for i, fname in enumerate(custom_facilities, 1):
            fname = fname.strip()
            if not fname:
                continue
            found = sap.find_place(
                fname,
                lat=prop_pin["lat"],
                lng=prop_pin["lng"],
            )
            if not found.get("ok"):
                print(f"  - ⚠️ 見つかりませんでした: {fname}")
                continue
            walked = sap.annotate_distance(
                [{**found, "ok": True}], prop_lat=prop_pin["lat"], prop_lng=prop_pin["lng"]
            )[0]
            dist_m = walked["distance_m"]
            walk_min = walked["walk_min_approx"]
            blurb_text = (
                custom_blurbs[i - 1]
                if custom_blurbs and i - 1 < len(custom_blurbs) and custom_blurbs[i - 1].strip()
                else f"徒歩{int(walk_min)}分。毎日の生活に便利なスポットです。"
            )
            facilities.append({
                "id": str(i),
                "query": fname,
                "name": fname,
                "category": "周辺施設",
                "lat": found["lat"],
                "lng": found["lng"],
                "ok": True,
                "isProperty": False,
                "resolvedName": found.get("name") or fname,
                "formatted": found.get("formatted") or "",
                "distance_m": round(dist_m),
                "walk_min_approx": walk_min,
                "blurb": blurb_text,
            })
    else:
        print("# 施設自動選定パイプライン（claude + OpenStreetMap）を実行中...")
        res = sap.run_pipeline(property_name=property_name, address=address, target=target)
        job_id = res["job_id"]
        prop_pin = res["property_pin"]
        facilities = res["facilities"]

    # 地図画像ペアのレンダリング
    print("# A4横クリーン地図 ＆ ピン位置合わせ用ガイド地図をレンダリング中...")
    pins_for_map = [prop_pin] + facilities
    target_dir.mkdir(parents=True, exist_ok=True)
    # 文字を後から直せる版（map.svg / map.pptx）は 00_編集用 に出す
    clean_img, c0_base, c0_with_pins = sap.render_c0_pair(pins_for_map, out_dir=target_dir / "00_編集用")

    # 保存
    clean_map_path = target_dir / "01_クリーン地図_A4横.png"
    pins_map_path = target_dir / "02_ピン位置合わせ用ガイド_A4横.png"
    assembly_sheet_path = target_dir / "03_Canva組立シート.md"
    result_json_path = target_dir / "result.json"

    c0_base.save(clean_map_path)
    c0_with_pins.save(pins_map_path)

    md_content = build_canva_markdown(
        property_name=property_name,
        address=address,
        target=target,
        property_pin=prop_pin,
        facilities=facilities,
        job_id=job_id,
    )
    assembly_sheet_path.write_text(md_content, encoding="utf-8")

    meta = {
        "job_id": job_id,
        "property_name": property_name,
        "address": address,
        "target": target,
        "property_pin": prop_pin,
        "facilities": facilities,
        "files": {
            "clean_map": str(clean_map_path),
            "pins_guide_map": str(pins_map_path),
            "canva_sheet": str(assembly_sheet_path),
        },
    }
    result_json_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n✅ 周辺MAP素材の生成が完了しました！")
    print(f"出力先: {target_dir}")
    print(f"  - 01_クリーン地図: {clean_map_path.name}")
    print(f"  - 02_ガイド地図: {pins_map_path.name}")
    print(f"  - 03_Canva組立シート: {assembly_sheet_path.name}")

    return meta


def main() -> int:
    parser = argparse.ArgumentParser(description="周辺マップ作成職人（S10）連携 地図素材生成 CLI")
    parser.add_argument("--property", help="物件名（例: 見本ハイツ）")
    parser.add_argument("--address", help="物件住所")
    parser.add_argument("--target", default="", help="想定ターゲット（任意）")
    parser.add_argument("--facilities", default="", help="カンマ区切りの施設名リスト（任意）")
    parser.add_argument("--blurbs", default="", help="パイプ区切りの吹き出し文言リスト（任意）")
    parser.add_argument("--card", default="", help="Grok Botが出力したYAML/JSONカードファイル（任意）")
    parser.add_argument("--out", default="", help="出力ディレクトリ（任意。無ければ設定の置き場）")

    args = parser.parse_args()

    prop = args.property
    addr = args.address
    target = args.target
    fac_list = None
    blurb_list = None

    if args.blurbs:
        # 空の所も残す（詰めると、後ろの施設の文言がずれる）
        blurb_list = [x.strip() for x in args.blurbs.split("|")]

    if args.card:
        card_p = Path(args.card).expanduser()
        if not card_p.is_file():
            print(f"エラー: カードのファイルがありません: {card_p}", file=sys.stderr)
            return 1
        card = parse_card(card_p.read_text(encoding="utf-8"))
        prop = card["property_name"] or prop
        addr = card["address"] or addr
        fac_list = card["facilities"] or None

    if args.facilities:
        fac_list = [x.strip() for x in args.facilities.split(",") if x.strip()]

    if not prop or not addr:
        print("エラー: --property と --address は必須です。（または --card を指定）", file=sys.stderr)
        return 1

    if args.out:
        out_p = Path(args.out).expanduser()
    else:
        out_p = None
        try:
            default_out_base()
        except FileNotFoundError as e:
            print(f"エラー: {e}", file=sys.stderr)
            return 1
    generate_map(
        property_name=prop,
        address=addr,
        target=target,
        custom_facilities=fac_list,
        custom_blurbs=blurb_list,
        out_dir=out_p,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
