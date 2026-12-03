# 周辺MAP OpenStreetMap 版（Google マップ不使用）— 2026-12-02

## なぜ替えたか

- Google マップの画面（スクショ・Static Maps・埋め込み）を、仲介会社へ配る周辺MAPの土台にするのはグレー（神大家の講座でも流用不可と説明あり）。
- Google の Geocoding／Places の結果は、Google の地図以外に載せることが利用規約で禁じられている。土台だけ OSM にして位置は Google、という混ぜ方もできない。そのため位置・徒歩分数も OSM 側で求める。

## 方式（選んだもの）

| 工程 | 使うもの | 外部への問い合わせ |
|---|---|---|
| 地図データ | Geofabrik の地域抽出 `chubu-latest.osm.pbf`（ODbL）を一度ダウンロードし、手元で読む | ダウンロード1回（月1回程度の更新で十分） |
| 地図の描画 | 自前描画（道路・線路・川・公園だけ。文字なし）→ PNG／SVG | なし |
| 住所 → 位置 | 国土地理院の住所検索 → 見つからない時だけ Nominatim | 物件1件につき1回（キャッシュ） |
| 施設 → 位置 | 手元データの名前一致（駅は駅、バス停はバス停だけで探す）→ 見つからない時だけ Nominatim（1件/秒・キャッシュ） | 0〜数回 |
| 徒歩分数 | 手元データの道路網で最短経路（歩けない道＝高速道路・私道などは除く）。道のり 80m=1分、1分未満は切り上げ | なし |
| 文字 | SVG の `<text>`、pptx のテキストボックス（画像に焼き込まない） | なし |
| 出典 | 画像右下に「地図データ © OpenStreetMap contributors  openstreetmap.org/copyright」を必ず入れる | — |

### 選ばなかったもの（理由）

- **公式タイル tile.openstreetmap.org**: 対話で見る地図向け。スクリプトでの取得・事前取得・オフライン利用は禁止（タイル利用ポリシー）。
- **Overpass 本家（overpass-api.de）**: 「商用のアプリ・サイトでの利用はほぼすべてポリシー違反」と Wiki に明記。
- **公開ルーティング（routing.openstreetmap.de／FOSSGIS）**: 1件/秒・「重い利用不可」。手元で計算できるので頼らない。
- **商用タイル（MapTiler 等）**: 有料プランや鍵の管理が増える。必須にしない。

### 根拠 URL

- タイル利用ポリシー: https://operations.osmfoundation.org/policies/tiles/
- Nominatim 利用ポリシー（1件/秒・UA・キャッシュ必須）: https://operations.osmfoundation.org/policies/nominatim/
- Overpass の公開サーバ（商用はほぼ違反）: https://wiki.openstreetmap.org/wiki/Overpass_API#Public_Overpass_API_instances
- FOSSGIS ルーティング: https://routing.openstreetmap.de/about.html
- 著作権・ODbL（印刷物は URL を印字）: https://www.openstreetmap.org/copyright
- 出典表記の指針（静止画・印刷物も地図のそばに表記）: https://osmfoundation.org/wiki/Licence/Attribution_Guidelines
- Geofabrik ダウンロード: https://download.geofabrik.de/asia/japan.html

> 法的な判断ではなく、各ページの記載を読んだ整理。ODbL の「派生データベース／制作物」の扱いは、
> 周辺MAP（印刷物＝制作物）では出典表記で足りる前提にしている（未確認点に記載）。

## 使い方

```bash
# 初回だけ（約520MB）
mkdir -p ~/.cache/shuhen_osm
curl -L -o ~/.cache/shuhen_osm/chubu-latest.osm.pbf https://download.geofabrik.de/asia/japan/chubu-latest.osm.pbf
/Users/matsunomasaharu2/selenium_env/venv/bin/python -m pip install osmium   # 無料

# 1枚作る（spec.json は scripts/shuhen_osm_map.py の説明を参照）
/Users/matsunomasaharu2/selenium_env/venv/bin/python scripts/shuhen_osm_map.py --spec spec.json --out 出力フォルダ
```

出力:

- `base.png` … 土台（文字なし・出典と縮尺入り）。A4横 300dpi 相当
- `map.svg` … 土台・ピン・文字の層（`<g id="labels">` の文字を直せる）
- `map.pptx` … base.png ＋ ピン図形 ＋ 文字のテキストボックス（PowerPoint で直す）
- `preview.png` … 確認用に全部重ねたもの（配布はしない）
- `points.json` … 位置の出どころ・道のり（m）・分数

周辺MAP 単独Web（`shuhen_auto_server.py`）と `jarvis_shuhen_map_gen.py` も同じ仕組みに切り替え済み。
ジョブフォルダの `osm/` に map.svg・map.pptx が出る。Gemini で施設を選ぶ所は従来どおり。

## 会員向けブラウザ版（GitHub Pages）— 2026-12-03 追加

`shuhen-osm.html`（叩き台）・`shuhen-map.html`（番号ピン）・`shuhen-auto.html`（単独Web）も Google をやめた。共通部品は `shuhen-osm-core.js`。

| 工程 | 使うもの | 理由 |
|---|---|---|
| 地図の土台 | **OpenFreeMap**（OSM のベクトル地図）を MapLibre GL で表示。文字・アイコンの層を全部外す | 商用可・キー不要・表示数の上限なし（https://openfreemap.org/ 、利用規約 https://openfreemap.org/tos/ ）。見ている画面をそのまま画像にするだけで、タイルを先回りして集めない |
| 住所 → 位置 | 国土地理院の住所検索 → Nominatim | 1秒1件・同じ問い合わせは保存して再利用 |
| 施設 → 位置 | Nominatim（物件のまわりに限定） | 同上 |
| 徒歩の道のり | FOSSGIS の経路計算（routing.openstreetmap.de） | 1秒1件・地図1枚で数件の少量利用 |
| 出典 | 地図の右下に「© OpenStreetMap contributors」、紙面に「地図表示 OpenFreeMap © OpenMapTiles」も | OpenFreeMap は印刷物に出典を求めている |

- 公式タイル（tile.openstreetmap.org）と Overpass 本家は使わない（旧 `shuhen-osm` の書き出しはタイルを集めていたので廃止）。
- Pages の配信ワークフローから Google Maps キーの埋め込みをやめた。GitHub の Secret `GOOGLE_MAPS_BROWSER_KEY` は消していない（消すかは松野さん判断）。
- 地図画像に文字を焼き込まない。施設名・分数は紙面の一覧（HTML の文字）と「文字編集用SVG」（`<text>` の層）で直す。

## 分数を手で決める・施設を手で足す（2026-12-03）

- **表示する分数**: Python 版は spec の `display_min`（数字だけなら「徒歩N分」）。ブラウザ版は一覧の「表示する分数」欄。空なら測った値。
  測った値は `measured.md`（Python）・一覧の「測った値」（ブラウザ）に参考として別に出し、表示の分数と混ぜない。
- **名前だけ**: `show_min: false`／一覧の「名前だけ」。
- **OSM に無い施設**: spec に `lat`・`lng`・`coord_source`（出典）を書く／ブラウザ版は一覧の「位置」に「緯度,経度」。OSM 本体は編集しない。
- **駅の出入口まで測る**: spec の `walk_to`（`lat`・`lng`・`ref`=OSM の要素 ID）。ピンは駅の位置のまま、道のりだけ出入口まで。

## まだ残っているもの

- 旧スクリプト `jarvis_shuhen_static_clean.py`・`jarvis_shuhen_capture_clean.py`・`shuhen_honda_style_trial.py`（記録用。冒頭に「旧・Google版」と表示）
- キー管理スクリプト（`jarvis_maps_key_*`・`jarvis_gcp_maps_api_key_create.py`）と Secret
- Prompt Share／Raimo の各プロンプト本文（「Googleマップ検索クエリ」の言い回し）

## 未確認点

- 駅の分数は、`walk_to` を書かないと OSM の駅の点（ホーム中央付近）までの道のり。出入口まで測る時は `walk_to` に出入口の点を書く
- 物件の位置は国土地理院の住所検索（地番の代表点）。建物の玄関とずれることがある
- OSM に載っていない店は Nominatim でも見つからないことがある → spec に lat/lng を直接書く
- ODbL の produced work の扱い（出典表記のみで足りるか）は専門家確認なし

## 次の形（v2・2026-12-03）

OpenStreetMap は文字なしの白地図だけに使い、場所は人が調べた「施設表」から pptx を組み立てる形を
`26_周辺MAP_v2_白地図とpptx_20261203.md`（`scripts/shuhen_map_v2.py`）に作った。
