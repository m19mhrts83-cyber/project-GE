# フロー — 修繕進捗要約係

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/115](https://jarvis-dashboard-amber.vercel.app/agent-team/115)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_8Oz3uZqP3nmvAm9-3S4MjiaR](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_8Oz3uZqP3nmvAm9-3S4MjiaR)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- 工程の正本: [`flow.json`](./flow.json)（state: draft）。この図は写し（`agent_builder_prompt.py --mermaid` と同じ）
- 更新: 2026-12-23（試運転版。工程10を追加。未決=U1〜U7。図の本人確認は後追い）
- 試運転: `python3 scripts/jarvis_repair_summary_115.py run --dry-run`（読むだけ・送らない・本番の記録に書かない）

```mermaid
flowchart TD
  subgraph L0["起動・入口・報告（サブフローの外）"]
    n_n01["1 ⚙️ 毎日10:30に起動（試運転は手で起動）"]
    n_n07["7 👤 要約および未確認事項の確認"]
    n_n09["9 ⚙️ 修繕進捗サマリの報告（試運転は下書きだけ）"]
    n_n10["10 ⚙️ 採用済み基準（判断ログ）を読む"]
  end
  subgraph L1["修繕情報収集と照合（フェーズ1）"]
    n_n02["2 ⚙️ パートナー確認連絡の取得（やり取り正本から）"]
    n_n03["3 ⚙️ 修繕案件情報の取得"]
    n_n04["4 🤖 案件突き合わせと差分検出（試運転は名前の一致だけ）"]
  end
  subgraph L2["要約・未確認事項の抽出（フェーズ2）"]
    n_n05["5 🤖 進捗要約と未確認事項の整理（試運転は規則だけの仮の版）"]
    n_n06["6 ⚙️ 進捗下書きの記録（試運転は output/ に）"]
  end
  subgraph L3["進捗台帳反映（フェーズ3）"]
    n_n08["8 ⚙️ 進捗レコードの更新（試運転ではしない）"]
  end
  start_(["▶ きっかけ: イベント・パートナー確認"])
  start_ --> n_n01
  n_n01 --> n_n10
  n_n10 --> n_n02
  n_n02 --> n_n03
  n_n03 --> n_n04
  n_n04 --> n_n05
  n_n05 --> n_n06
  n_n06 --> n_n07
  n_n07 -->|"承認された物だけ"| n_n08
  n_n07 -.->|"要約が違うと言われた時だけ（今…"| n_n05
  n_n08 --> n_n09
  n_n07 -->|"見送り・期限切れの時（反映せず…"| n_n09
  n_n09 ==>|"次の定時"| n_n01
  subgraph OUT_["Slack の報告先"]
    ch_n_report{{"📣 Slack #35;report"}}
    ch_n_consult{{"📣 Slack #35;consult"}}
  end
  n_n09 -->|"報告"| ch_n_report
  n_n09 -->|"相談"| ch_n_consult
  linkStyle 0 stroke:#0f766e,stroke-width:2px
  linkStyle 13 stroke:#15803d,stroke-width:2px,stroke-dasharray:6 4
  linkStyle 14 stroke:#c2410c,stroke-width:2px,stroke-dasharray:6 4
  classDef human fill:#fde7c8,stroke:#b8741a,color:#3b2405
  classDef ai fill:#e3dcfb,stroke:#6b4fd8,color:#21124d
  classDef prog fill:#d6ecfa,stroke:#2a7ab8,color:#0b2a40
  classDef ext fill:#d9f2e2,stroke:#2f8f57,color:#0d3320
  classDef unk fill:#eeeeee,stroke:#888888,color:#222222,stroke-dasharray:4 3
  classDef start fill:#ccfbf1,stroke:#0f766e,color:#073b36,stroke-width:2px
  classDef reportnode stroke-width:3px
  class start_ start
  style ch_n_report fill:#ffffff,stroke:#15803d,color:#15803d,stroke-width:2px
  style ch_n_consult fill:#ffffff,stroke:#c2410c,color:#c2410c,stroke-width:2px
  class n_n07 human
  class n_n04,n_n05 ai
  class n_n01,n_n02,n_n03,n_n06,n_n08,n_n09,n_n10 prog
  class n_n09 reportnode
```

## ステップ一覧

| # | 工程 | 主体 | 実行者 | 実装 | 印 |
|---|---|---|---|---|---|
| 1 | 毎日10:30に起動（試運転は手で起動） | プログラム | 定時の実行基盤は未決（U1）。試運転は scripts/jarvis_repair_summary_115.py run --dry-run を手で | 試運転 | 未決 |
| 2 | パートナー確認連絡の取得（やり取り正本から） | プログラム | scripts/jarvis_repair_summary_115.py read_messages（ローカルの 5.やり取り.md を読むだけ） | 試運転 | 仮置き |
| 3 | 修繕案件情報の取得 | プログラム | scripts/jarvis_repair_summary_115.py read_cases（読むだけ） | 試運転 | 未決 |
| 4 | 案件突き合わせと差分検出（試運転は名前の一致だけ） | AI | 本番は AI（工事ごとの突き合わせ）。試運転は規則だけ（相手の名前が物件の記録にあるか） | 試運転 | 未決 |
| 5 | 進捗要約と未確認事項の整理（試運転は規則だけの仮の版） | AI | 本番は AI（要約文）。試運転は規則だけ（相手ごとの件数・最後の日付・返信待ち） | 試運転 | 仮置き |
| 6 | 進捗下書きの記録（試運転は output/ に） | プログラム | scripts/jarvis_repair_summary_115.py write_outputs | 試運転 | 未決 |
| 7 | 要約および未確認事項の確認 | 人 | 松野さん | 手動 | 未決 |
| 8 | 進捗レコードの更新（試運転ではしない） | プログラム | 未決（U5） | 未着手 | 未決 |
| 9 | 修繕進捗サマリの報告（試運転は下書きだけ） | プログラム | scripts/jarvis_repair_summary_115.py（下書き）／本番は Slack | 試運転 | 仮置き |
| 10 | 採用済み基準（判断ログ）を読む | プログラム | scripts/jarvis_repair_summary_115.py load_standards（読むだけ・AI なし） | 試運転 | 仮置き |

印は 確定／仮置き／未決（赤＝未決・黄＝仮置き の図は `run` の隣の `review` で出る）。

## 人に聞くこと（未決・仮置き）

- **U1** n01 毎日10:30の定時の実行基盤（未決）
- **U2** n02 修繕の連絡の見分け方（仮置きA）
- **U3** n05 返信待ちの日数と見る期間（仮置きA）
- **U4** n03・n04 工事ごとの台帳と突き合わせ（未決）
- **U5** n06・n08 要約の反映先（未決）
- **U6** n09 報告先（仮置きA）
- **U7** n07 人が確かめる入口（未決）
