# フロー（Flowforge 写し）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/812](https://jarvis-dashboard-amber.vercel.app/agent-team/812)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_Bg6KgS6OkPTWMeQZ1DnJLf59](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_Bg6KgS6OkPTWMeQZ1DnJLf59)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- 正本: [`flow.json`](./flow.json)（この図はそこから起こした写し。直す時は flow.json）
- 状態: 試運転あり（2026-12-27）。赤＝未決、黄＝仮置き。AI は使わない

```mermaid
flowchart TD
  n01["n01 起動（手動の試運転）"] --> n02["n02 タスクと残り棚を読む"]
  n02 --> n03["n03 理由と優先度を分ける"]
  n03 --> n04["n04 下書きを作る"]
  n04 --> n05["n05 人が確かめる"]
  n04 --> n07["n07 件数のまとめ"]
  n05 -->|反映すると決めた| n06["n06 タスクに反映（今はしない）"]
  n06 --> n07
  n07 --> n08["n08 知らせ（今は送らない）"]
  n05 -.直した後・了承で1回.-> n02
  n05 -.線や分け方は次の回から.-> n03
  classDef red fill:#fdd,stroke:#c00,color:#000
  classDef yellow fill:#ffd,stroke:#b80,color:#000
  class n01,n02,n05,n06,n08 red
  class n03,n04,n07 yellow
```

| 番号 | 工程 | 種別 | 実行者・道具 | 印 | 実装 | 成功／部分／失敗 |
|---|---|---|---|---|---|---|
| n01 | 起動（今は手で試運転） | 人 | 松野さん・エージェントが scripts/jarvis_shelf_inventory_812.py trial を実行 | 未決 | 手動 | 起動して run_id が付く／—／停止スイッチで何もしない（skipped_disabled と記録） |
| n02 | 未完了タスクと残り棚を読む | プログラム | scripts/jarvis_shelf_inventory_812.py（Todoist は GET だけ） | 未決 | 試運転 | 全プロジェクトと md が読めた／読めない物がある → partial／どれも読めない → failed |
| n03 | 止まっている理由と優先度を分ける | プログラム | scripts/jarvis_shelf_inventory_812.py classify（規則だけ。AI なし） | 仮置き | 試運転 | 全件に優先度が付く／—／— |
| n04 | 棚卸しの下書きを作る | プログラム | scripts/jarvis_shelf_inventory_812.py draft_report | 仮置き | 試運転 | 下書きが保存できた／読めなかった物を末尾に書く／保存できない → 終了コード1 |
| n05 | 人が結果と優先度を確かめる | 人 | 松野さん | 未決 | 手動 | 判断が記録された／一部だけ判断した／判断できない → 保留のまま（次の回も同じ候補が出る） |
| n06 | 承認された内容をタスクに反映（今はしない） | プログラム | 未定（試運転はしない） | 未決 | 未着手 | —／—／— |
| n07 | 共有用のまとめを作る | プログラム | scripts/jarvis_shelf_inventory_812.py summarize・format_summary | 仮置き | 試運転 | 件数が出る（全部読めた時は前回との差も）／読み漏れがある回は前回との差を出さない／— |
| n08 | 結果の知らせ（今は送らない） | プログラム | scripts/jarvis_shelf_inventory_812.py（would_post を残し、画面に要約を出すだけ） | 未決 | 器だけ | —／—／— |

入力・保存先・画面反映先・報告先は `flow.json` の各工程にある。下書きの保存（n04）と Todoist への反映（n06）は別。

## 松野さんに聞く問い（1問ずつ）

- **Q1（n05・n06）812 はどこまでやるか（318 Todoist消化係との分担）** — A: 棚卸しの報告だけ。閉じる・更新は318に任せる ／ B: 松野さんが決めた分は812が Todoist に反映する ／ C: 812 は作らず318の週の整理に入れる。おすすめ A（書き込みの仕組みが1つで済む）
- **Q2（n01）いつ動かすか** — A: 頼まれた時だけ ／ B: 毎週土曜の朝（金曜の週の整理の後の状態を見る） ／ C: 下書きどおり毎週金曜10:00。おすすめ B（整理した後に残った物が「残り棚」になる）
- **Q3（n03）何日動きが無ければ「停滞」か** — A: 14日（閉じ確認は60日） ／ B: 30日（閉じ確認は90日） ／ C: 60日（閉じ確認は180日）。おすすめ B（HOLD の見直しと同じ30日）
- **Q4（n08）結果をどこに出すか** — A: Slack #ops に件数だけ1通 ／ B: #ops に件数と閉じ確認の候補の題名（最大10件） ／ C: 出さず Mac の下書きだけ。おすすめ B（判断に使える。1通で済む）
- **Q5（n02）棚卸しの対象はどこまでか** — A: Todoist と残り棚の md（今のまま） ／ B: Todoist だけ（md は古いので外す） ／ C: A に KURASHIFT の案件も足す。おすすめ A（案件は KURASHIFT の画面で見られる）
