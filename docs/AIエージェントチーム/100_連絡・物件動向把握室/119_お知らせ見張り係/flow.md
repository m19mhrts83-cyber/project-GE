# フロー — お知らせ見張り係（119）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/119](https://jarvis-dashboard-amber.vercel.app/agent-team/119)と、このフォルダの [`flow.json`](./flow.json)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- 工程の正本: [`flow.json`](./flow.json)（state: draft）。この図は写し（`agent_builder_prompt.py --mermaid` と同じ）
- 更新: 2026-12-13

```mermaid
flowchart TD
  subgraph L0["起動・入口・報告（サブフローの外）"]
    n_n01["1 ⚙️ 合図｜管理用 Gmail に新しいメールが届く"]
    n_n02["2 ⚙️ 語でふるう（AI なし）"]
    n_n03["3 🤖 当たった物だけ読み取る"]
    n_n04["4 ⚙️ 二度知らせない照合"]
    n_n05["5 ⚙️ 知らせる｜急ぎは DM・それ以外は夜のまとめ"]
    n_n06["6 👤 本人が対応する【人が確かめる】"]
    n_n07["7 ⚙️ 期日前日の念押し"]
    n_n08["8 🤖 土曜の見直し【人が確かめる】"]
  end
  n_n01 --> n_n02
  n_n02 -->|"語に当たった"| n_n03
  n_n03 --> n_n04
  n_n04 -->|"新規と判定"| n_n05
  n_n05 --> n_n06
  n_n06 -->|"ボタンが「まだ」"| n_n07
  n_n07 ==>|"念押しのあと本人が対応"| n_n06
  n_n06 -->|"済んだ／対象外"| n_n08
  n_n01 -->|"Gmail が読めない・合図が…"| n_n05
  n_n05 -.->|"失敗時: 直ったら再開"| n_n01
  n_n08 ==>|"語の一覧を直した時"| n_n02
  subgraph OUT_["Slack の報告先"]
    ch_n_report{{"📣 Slack #35;report"}}
    ch_n_slack{{"📣 Slack（チャンネル未記入）"}}
  end
  n_n05 -->|"報告"| ch_n_report
  n_n08 -->|"報告"| ch_n_report
  n_n07 -->|"合図"| ch_n_slack
  linkStyle 11 stroke:#15803d,stroke-width:2px,stroke-dasharray:6 4
  linkStyle 12 stroke:#15803d,stroke-width:2px,stroke-dasharray:6 4
  linkStyle 13 stroke:#7c3aed,stroke-width:2px,stroke-dasharray:6 4
  classDef human fill:#fde7c8,stroke:#b8741a,color:#3b2405
  classDef ai fill:#e3dcfb,stroke:#6b4fd8,color:#21124d
  classDef prog fill:#d6ecfa,stroke:#2a7ab8,color:#0b2a40
  classDef ext fill:#d9f2e2,stroke:#2f8f57,color:#0d3320
  classDef unk fill:#eeeeee,stroke:#888888,color:#222222,stroke-dasharray:4 3
  classDef start fill:#ccfbf1,stroke:#0f766e,color:#073b36,stroke-width:2px
  classDef reportnode stroke-width:3px
  style ch_n_report fill:#ffffff,stroke:#15803d,color:#15803d,stroke-width:2px
  style ch_n_slack fill:#ffffff,stroke:#7c3aed,color:#7c3aed,stroke-width:2px
  class n_n06 human
  class n_n03,n_n08 ai
  class n_n01,n_n02,n_n04,n_n05,n_n07 prog
  class n_n05,n_n07,n_n08 reportnode

```

## ステップ一覧

| # | 工程 | 主体 | 実行者 | 実装 |
|---|---|---|---|---|
| 1 | 合図｜管理用 Gmail に新しいメールが届く | プログラム | プログラム（Orca 自動実行 gmail.new_email） | 未着手 |
| 2 | 語でふるう（AI なし） | プログラム | プログラム | 未着手 |
| 3 | 当たった物だけ読み取る | AI | AI（Sonnet） | 未着手 |
| 4 | 二度知らせない照合 | プログラム | プログラム（Supabase の記録・アイテム） | 未着手 |
| 5 | 知らせる｜急ぎは DM・それ以外は夜のまとめ | プログラム | プログラム＋AI（文面の整形） | 未着手 |
| 6 | 本人が対応する【人が確かめる】 | 人 | 松野さん | 未着手 |
| 7 | 期日前日の念押し | プログラム | プログラム（Orca 1回きりの自動実行） | 未着手 |
| 8 | 土曜の見直し【人が確かめる】 | AI | AI＋松野さん（語の足し引きは大佐の案から選ぶ） | 未着手 |
