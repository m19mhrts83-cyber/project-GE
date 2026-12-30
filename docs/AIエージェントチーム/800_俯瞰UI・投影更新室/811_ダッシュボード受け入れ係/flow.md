# フロー— ダッシュボード受け入れ係（811）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/811](https://jarvis-dashboard-amber.vercel.app/agent-team/811)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_ju7-AkIAiaWd0Wustr5WjV-R](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ju7-AkIAiaWd0Wustr5WjV-R)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- 正本: [`flow.json`](./flow.json)（この図はそこから起こした写し。直す時は flow.json）
- 状態: 運用（2026-12-31〜。見張りと記録だけ）。赤＝未決、黄＝仮置き。AI は使わない

```mermaid
flowchart TD
  n01["n01 起動（毎日17:45・仮置き）"] --> n02["n02 本番の配備の版を読む"]
  n02 --> n03["n03 画面用データの更新差分"]
  n03 --> n04["n04 正本と突き合わせ"]
  n04 -->|食い違いがある| n05["n05 人が見る"]
  n04 --> n06["n06 記録"]
  n05 -.判断を残す.-> n06
  n06 --> n07["n07 起票（入れていない・件数の記録）"]
  n07 --> n08["n08 知らせ（入れていない）"]
  n05 -.直した後・了承で1回.-> n02
  n05 -.仕様変更なら次回の比べ方.-> n04
  classDef red fill:#fdd,stroke:#c00,color:#000
  classDef yellow fill:#ffd,stroke:#b80,color:#000
  class n02,n05,n07,n08 red
  class n01,n03,n04,n06 yellow
```

| 番号 | 工程 | 種別 | 実行者・道具 | 印 | 実装 | 成功／部分／失敗 |
|---|---|---|---|---|---|---|
| n01 | 起動（毎日17:45。手でも動かせる） | プログラム | Mac の launchd → launchd/dashboard_acceptance_811_runner.sh → scripts/jarvis_dashboard_acceptance_811.py run | 仮置き | 試運転 | 起動して run_id が付く／—／停止スイッチ JARVIS_DASHBOARD_811_DISABLE=1 で何もしない（skipped_disabled と記録） |
| n02 | 本番が配備しているコミットを読む（画面そのものは開かない） | プログラム | scripts/jarvis_dashboard_acceptance_811.py（gh で GitHub の deployments と commit status を読むだけ） | 未決 | 稼働 | 配備に main の画面の変更が入っている／配備を読めない／変更から30分以内／Vercel が pending で60分以内の配備待ち → unknown／Vercel の配備が失敗（回数の上限を含む）・pending のまま60分超 → failed／それ以外で30分を超えても入っていない → mismatch |
| n03 | 画面用データの更新差分を取る（直近24時間） | プログラム | scripts/jarvis_dashboard_acceptance_811.py（git fetch と git log） | 仮置き | 稼働 | 一覧が取れる（0件でも成功）／git fetch に失敗・履歴を読めない → unknown／— |
| n04 | 正本と、本番に出ている画面用データを突き合わせる | プログラム | scripts/jarvis_dashboard_acceptance_811.py（規則だけ。AI なし） | 仮置き | 稼働 | 食い違い 0 件／読めない物がある・配備コミットが分からない → unknown（OK にしない）／食い違いが1件以上 → failed |
| n05 | 食い違いが誤りか仕様変更かを人が見る | 人 | 松野さん（一次の仕分けを誰がするかは Q6） | 未決 | 手動 | 判断が記録された／一部だけ判断した／判断できない → 保留のまま（次回も同じ食い違いが出る） |
| n06 | 点検の結果を Mac の記録に残す | プログラム | scripts/jarvis_dashboard_acceptance_811.py save_run | 仮置き | 稼働 | 3つとも書けた／—／書けない → 終了コード0以外（定時の失敗として残る） |
| n07 | 食い違いの起票（入れていない。件数の記録だけ） | プログラム | scripts/jarvis_dashboard_acceptance_811.py（would_file に件数を残すだけ） | 未決 | 器だけ | —／—／— |
| n08 | 結果の知らせ（入れていない） | プログラム | scripts/jarvis_dashboard_acceptance_811.py（would_post を残し、画面には要約を出すだけ） | 未決 | 器だけ | —／—／— |

入力・保存先・画面反映先・報告先は `flow.json` の各工程にある。保存（n06）と画面に出たかの確認（n02・n04）は別。

## 松野さんに聞く問い（1問ずつ）

- **Q1（n01）いつ動かすか** — A: 頼まれた時だけ ／ B: 毎日 17:45（GitHub の定時。読むだけ） ／ C: 画面の変更が main に入った後だけ。おすすめ B（Mac が止まっていても動き、AI の使用量はゼロ）
- **Q2（n02）描かれた画面の数字・見た目まで見るか** — A: 版とデータまで（今のまま） ／ B: ログインしたブラウザで画面の数字も見る ／ C: 数字は週1回、人が目で見る。おすすめ A（B はログインと壊れやすい画面操作が増える）
- **Q3（n03・n04）どの画面を受け入れの対象にするか** — A: /agent-team だけ ／ B: お金・見張りなど Supabase から出る画面の件数も ／ C: 物件の画面も。おすすめ A で始め、食い違いを見逃した画面が出たら足す
- **Q4（n08）Slack に出すのはいつか** — A: 食い違い・読めない時だけ #ops ／ B: 毎回1行 #report ／ C: 出さず記録だけ。おすすめ A（814 と同じ出し方）
- **Q5（n07）食い違いをどこに課題として残すか** — A: Todoist に1件（同じ中身は重ねない） ／ B: 起票せず #ops の1通だけ ／ C: 室の隊長に渡す。おすすめ B で始める（件数が出てから起票を考える）
- **Q6（n05）食い違いを最初に見るのは誰か** — A: 松野さんが直接 ／ B: ポン隊長が仕分けて、仕様変更か分からない物だけ松野さん。おすすめ B（手間が少ない）
