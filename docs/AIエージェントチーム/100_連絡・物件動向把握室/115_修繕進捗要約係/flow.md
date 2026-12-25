# フロー — 修繕進捗要約係

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/115](https://jarvis-dashboard-amber.vercel.app/agent-team/115)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_8Oz3uZqP3nmvAm9-3S4MjiaR](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_8Oz3uZqP3nmvAm9-3S4MjiaR)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- 工程の正本: [`flow.json`](./flow.json)。この図は写し（`agent_builder_prompt.py --mermaid` と同じ）
- 更新: 2026-12-25（運用版。未決は無し。図の本人確認は後追い）
- 定時: 毎日10:30（Mac の launchd）。試し: `python3 scripts/jarvis_repair_summary_115.py run --dry-run`

```mermaid
flowchart TD
  subgraph L0["起動・入口・報告（サブフローの外）"]
    n_n01["1 ⚙️ 毎日10:30に起動"]
    n_n07["7 👤 要約および未確認事項の確認"]
    n_n09["9 ⚙️ ＃report へ報告（返信待ちの日は ＃consul…"]
    n_n10["10 ⚙️ 採用済み基準（判断ログ）を読む"]
  end
  subgraph L1["修繕情報収集と照合（フェーズ1）"]
    n_n02["2 ⚙️ パートナー確認連絡の取得（やり取り正本から）"]
    n_n03["3 ⚙️ 修繕案件情報の取得"]
    n_n04["4 ⚙️ 物件の修繕ファイルに載った相手かで分ける"]
  end
  subgraph L2["要約・未確認事項の抽出（フェーズ2）"]
    n_n05["5 ⚙️ 相手ごとの要約と返信待ちの整理"]
    n_n06["6 ⚙️ 要約を output/ に残す"]
  end
  subgraph L3["記録への反映（しない）"]
    n_n08["8 ⚙️ 記録への反映はしない"]
  end
  start_(["▶ きっかけ: 時間（毎日10:30）・毎日10:30"])
  start_ --> n_n01
  n_n01 --> n_n10
  n_n10 --> n_n02
  n_n02 --> n_n03
  n_n03 --> n_n04
  n_n04 --> n_n05
  n_n05 --> n_n06
  n_n06 --> n_n08
  n_n08 --> n_n09
  n_n09 -->|"報告を見た時"| n_n07
  n_n07 -.->|"要約が違うと言われた時だけ（今…"| n_n05
  n_n09 ==>|"次の定時"| n_n01
  subgraph OUT_["Slack の報告先"]
    ch_n_report{{"📣 Slack #35;report"}}
    ch_n_consult{{"📣 Slack #35;consult"}}
    ch_n_ops{{"📣 Slack #35;ops"}}
  end
  n_n09 -->|"報告"| ch_n_report
  n_n09 -->|"相談"| ch_n_consult
  n_n09 -->|"異常"| ch_n_ops
  linkStyle 0 stroke:#0f766e,stroke-width:2px
  linkStyle 12 stroke:#15803d,stroke-width:2px,stroke-dasharray:6 4
  linkStyle 13 stroke:#c2410c,stroke-width:2px,stroke-dasharray:6 4
  linkStyle 14 stroke:#b91c1c,stroke-width:2px,stroke-dasharray:6 4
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
  style ch_n_ops fill:#ffffff,stroke:#b91c1c,color:#b91c1c,stroke-width:2px
  class n_n07 human
  class n_n01,n_n02,n_n03,n_n04,n_n05,n_n06,n_n08,n_n09,n_n10 prog
  class n_n09 reportnode
```

## ステップ一覧

| # | 工程 | 主体 | 実行者 | 実装 |
|---|---|---|---|---|
| 1 | 毎日10:30に起動 | プログラム | Mac の launchd（launchd/repair_summary_115_runner.sh）。登録は scripts/install_repair_summary_115_launchd.sh | 試運転 |
| 2 | パートナー確認連絡の取得（やり取り正本から） | プログラム | scripts/jarvis_repair_summary_115.py read_messages（ローカルの 5.やり取り.md を読むだけ） | 試運転 |
| 3 | 修繕案件情報の取得 | プログラム | scripts/jarvis_repair_summary_115.py read_cases（読むだけ） | 試運転 |
| 4 | 物件の修繕ファイルに載った相手かで分ける | プログラム | scripts/jarvis_repair_summary_115.py match（規則だけ・AI なし） | 試運転 |
| 5 | 相手ごとの要約と返信待ちの整理 | プログラム | scripts/jarvis_repair_summary_115.py summarize（規則だけ・AI なし） | 試運転 |
| 6 | 要約を output/ に残す | プログラム | scripts/jarvis_repair_summary_115.py write_summary | 試運転 |
| 7 | 要約および未確認事項の確認 | 人 | 松野さん | 手動 |
| 8 | 記録への反映はしない | プログラム | なし（台帳を作らない） | 手動 |
| 9 | #report へ報告（返信待ちの日は #consult も） | プログラム | scripts/jarvis_repair_summary_115.py report → scripts/jarvis_slack_webhook_post.py | 試運転 |
| 10 | 採用済み基準（判断ログ）を読む | プログラム | scripts/jarvis_repair_summary_115.py load_standards（読むだけ・AI なし） | 試運転 |

実装が「試運転」の工程は、本番の定時で1回確かめたら「稼働」にする。

## 決まったこと

- **D1** 115 は作り直さない。置き場の読み取りは既存の YORITOORI_BASE_PATH、試運転は読むだけで、output/ と ~/.jarvis_state/115/ だけに書く
- **D2** 定時は Mac の launchd で毎日10:30
- **D3** 修繕の見分けは物件の修繕ファイルに載った相手を優先し、語の一致だけの物は「要確認」
- **D4** 返信待ちは3日で拾う。見る範囲は30日分
- **D5** 工事の台帳は作らない
- **D6** 反映は Slack と output/ だけ
- **D7** 出し先は #report。返信待ちがある日だけ #consult にも出す
- **D8** 確認は音声・チャット
