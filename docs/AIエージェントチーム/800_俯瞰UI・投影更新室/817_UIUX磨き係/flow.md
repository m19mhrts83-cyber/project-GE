# フロー — UIUX磨き係（817）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/817](https://jarvis-dashboard-amber.vercel.app/agent-team/817)と、このフォルダの [`flow.json`](./flow.json)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- 工程の正本: [`flow.json`](./flow.json)。この図は写し（`agent_builder_prompt.py --mermaid` と同じ）
- 更新: 2026-12-25（運用版。未決は無し。図の本人確認は後追い）

```mermaid
flowchart TD
  subgraph L0["毎日1テーマの磨きサイクル（月・木 dashboard／火・金 kurashi…"]
    n_n01["1 ⚙️ 毎朝9:00に隊長を起こす"]
    n_n02["2 🤖 今日のアプリとテーマを1つ選ぶ"]
    n_n03["3 🤖 大きい変更は提案だけで止める"]
    n_n04["4 🤖 工兵が直して PR、前後の画面を撮る"]
    n_n05["5 🤖 隊長が点検してマージ"]
    n_n06["6 🤖 触った軸を採点し直し、済みと点数を残す"]
    n_n07["7 🤖 金曜12:00に ＃report へ報告"]
    n_n08["8 👤 松野さんが見て指摘する"]
    n_n09["9 🤖 指摘を記録し、早めに直す"]
    n_n10["10 🤖 日曜：3アプリを採点し直し、点数の推移を見る"]
    n_n11["11 🤖 週の初めの調べ（月曜、テーマを選ぶ前）"]
    n_n12["12 🤖 松野さんの提案を受ける"]
    n_n13["13 🤖 月曜の調べの最初に news チャンネル を読む"]
    n_n14["14 ⚙️ 採用済み基準（好み帳・判断ログ）を読む"]
  end
  start_(["▶ きっかけ: 時間（毎朝9:00起動・金12:00報告）・毎朝9:00"])
  start_ --> n_n01
  start_ --> n_n12
  n_n01 -->|"月曜だけ"| n_n13
  n_n01 -->|"火〜土"| n_n14
  n_n13 --> n_n11
  n_n11 --> n_n14
  n_n02 -->|"画面3枚以上か新しい部品の時だけ"| n_n03
  n_n02 -->|"小さい変更"| n_n04
  n_n03 -->|"松野さんが案を選んだ時だけ"| n_n04
  n_n04 --> n_n05
  n_n05 --> n_n06
  n_n05 -.->|"点検で不合格の時だけ"| n_n04
  n_n06 -->|"金曜12:00にまとめて"| n_n07
  n_n07 --> n_n08
  n_n08 -->|"指摘が出た時"| n_n09
  n_n09 -.->|"直しが要る時だけ"| n_n04
  n_n01 -->|"日曜だけ"| n_n10
  n_n10 --> n_n07
  n_n09 ==>|"次の朝"| n_n02
  n_n12 -->|"次の朝の候補の一番上に置く"| n_n02
  n_n12 -->|"小さい物だけ（その日のアプリで…"| n_n04
  n_n14 --> n_n02
  subgraph OUT_["Slack の報告先"]
    ch_n_report{{"📣 Slack #35;report"}}
    ch_n_ai_hub{{"📣 Slack #35;ai-hub"}}
  end
  n_n07 -->|"報告"| ch_n_report
  n_n07 -->|"合図"| ch_n_ai_hub
  linkStyle 0 stroke:#0f766e,stroke-width:2px
  linkStyle 1 stroke:#0f766e,stroke-width:2px
  linkStyle 22 stroke:#15803d,stroke-width:2px,stroke-dasharray:6 4
  linkStyle 23 stroke:#7c3aed,stroke-width:2px,stroke-dasharray:6 4
  classDef human fill:#fde7c8,stroke:#b8741a,color:#3b2405
  classDef ai fill:#e3dcfb,stroke:#6b4fd8,color:#21124d
  classDef prog fill:#d6ecfa,stroke:#2a7ab8,color:#0b2a40
  classDef ext fill:#d9f2e2,stroke:#2f8f57,color:#0d3320
  classDef unk fill:#eeeeee,stroke:#888888,color:#222222,stroke-dasharray:4 3
  classDef start fill:#ccfbf1,stroke:#0f766e,color:#073b36,stroke-width:2px
  classDef reportnode stroke-width:3px
  class start_ start
  style ch_n_report fill:#ffffff,stroke:#15803d,color:#15803d,stroke-width:2px
  style ch_n_ai_hub fill:#ffffff,stroke:#7c3aed,color:#7c3aed,stroke-width:2px
  class n_n08 human
  class n_n02,n_n03,n_n04,n_n05,n_n06,n_n07,n_n09,n_n10,n_n11,n_n12,n_n13 ai
  class n_n01,n_n14 prog
  class n_n07 reportnode
```

## ステップ一覧

| # | 工程 | 主体 | 実行者 | 実装 |
|---|---|---|---|---|
| 1 | 毎朝9:00に隊長を起こす | プログラム | Orca 定時 | 稼働 |
| 2 | 今日のアプリとテーマを1つ選ぶ | AI | 隊長（Claude）＋ scripts/jarvis_uiux_week.py today（試運転は scripts/jarvis_uiux_817.py） | 稼働 |
| 3 | 大きい変更は提案だけで止める | AI | 隊長＋ scripts/jarvis_uiux_loop.py put | 稼働 |
| 4 | 工兵が直して PR、前後の画面を撮る | AI | 工兵（Sonnet。見た目の設計が重い時だけ Opus） | 稼働 |
| 5 | 隊長が点検してマージ | AI | 隊長（Claude） | 稼働 |
| 6 | 触った軸を採点し直し、済みと点数を残す | AI | 隊長（Claude）＋ scripts/jarvis_uiux_week.py score・mark（試運転は見るだけ） | 稼働 |
| 7 | 金曜12:00に #report へ報告 | AI | 隊長＋ Slack #report | 試運転 |
| 8 | 松野さんが見て指摘する | 人 | 松野さん（Slack か大佐） | 未着手 |
| 9 | 指摘を記録し、早めに直す | AI | 隊長＋ scripts/jarvis_uiux_loop.py log-fix | 未確認 |
| 10 | 日曜：3アプリを採点し直し、点数の推移を見る | AI | 隊長（Claude）＋ scripts/jarvis_uiux_week.py score・trend | 稼働 |
| 11 | 週の初めの調べ（月曜、テーマを選ぶ前） | AI | 隊長（Claude）＋ Web 検索 | 未確認 |
| 12 | 松野さんの提案を受ける | AI | 隊長（Claude）。提案は松野さん → 大佐が Orca の札「UIUX提案」で置く | 未確認 |
| 13 | 月曜の調べの最初に news チャンネル を読む | AI | 隊長（Claude）＋ orca slack read（読むだけ） | 未確認 |
| 14 | 採用済み基準（好み帳・判断ログ）を読む | プログラム | scripts/jarvis_uiux_817.py load_standards（読むだけ・AI なし） | 試運転 |
