# フロー — 号室入居台帳係（118）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/118](https://jarvis-dashboard-amber.vercel.app/agent-team/118)と、このフォルダの [`flow.json`](./flow.json)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- 工程の正本: [`flow.json`](./flow.json)（state: draft）。この図は写し（`agent_builder_prompt.py --mermaid` と同じ）
- 更新: 2026-12-06

```mermaid
flowchart TD
  subgraph L0["号室入居台帳"]
    n_n01["1 🌐 明細・入退去連絡が届く"]
    n_n02["2 ⚙️ やり取りと添付を取り込む"]
    n_n03["3 🤖 紙明細の写真を読み取る"]
    n_n04["4 ⚙️ 新しい送金明細を読む"]
    n_n05["5 ⚙️ 部屋行から号室×月の状態を出す"]
    n_n06["6 ⚙️ やり取りから予兆を拾う"]
    n_n07["7 ⚙️ 明細の確定・予兆・今の記録を照合"]
    n_n08["8 👤 食い違いを確認ボタンで決める"]
    n_n09["9 ⚙️ 号室の記録を保存"]
    n_n10["10 ⚙️ 画面の反映を確かめる"]
    n_n11["11 ⚙️ 変化があった時だけ報告"]
  end
  n_n01 --> n_n02
  n_n01 -->|"紙明細の時"| n_n03
  n_n02 --> n_n04
  n_n02 --> n_n06
  n_n03 --> n_n05
  n_n04 --> n_n05
  n_n05 --> n_n07
  n_n06 --> n_n07
  n_n07 -->|"一致以外で明細が根拠"| n_n09
  n_n07 -->|"空欄だけ・契約者のみ"| n_n08
  n_n08 -->|"入居／空室"| n_n09
  n_n08 -->|"保留"| n_n11
  n_n09 --> n_n10
  n_n10 --> n_n11
  n_n05 -.->|"今回の取り直し: 明細が読めな…"| n_n04
  n_n10 -.->|"今回の取り直し: 反映がずれた"| n_n09
  n_n08 ==>|"次回基準: 松野さんが『この言…"| n_n06
  classDef human fill:#fde7c8,stroke:#b8741a,color:#3b2405
  classDef ai fill:#e3dcfb,stroke:#6b4fd8,color:#21124d
  classDef prog fill:#d6ecfa,stroke:#2a7ab8,color:#0b2a40
  classDef ext fill:#d9f2e2,stroke:#2f8f57,color:#0d3320
  classDef unk fill:#eeeeee,stroke:#888888,color:#222222,stroke-dasharray:4 3
  class n_n08 human
  class n_n03 ai
  class n_n02,n_n04,n_n05,n_n06,n_n07,n_n09,n_n10,n_n11 prog
  class n_n01 ext

```

## ステップ一覧

| # | 工程 | 主体 | 実行者 | 実装 |
|---|---|---|---|---|
| 1 | 明細・入退去連絡が届く | 外部サービス | 管理会社（LINE／メール／Chatwork／紙） | 実装済 |
| 2 | やり取りと添付を取り込む | プログラム | 111 パートナー連絡整理係の既存取込（GHA 朝・LINE OA 15分・夜 CHRLINE） | 実装済 |
| 3 | 紙明細の写真を読み取る | AI | Miss Lemon（Claude Code・定額枠） | 手動 |
| 4 | 新しい送金明細を読む | プログラム | jarvis_rent_deposit_ingest.pdf_text（一時フォルダへ cp してから読む）／launchd dashboard-push 12:30 | 実装済 |
| 5 | 部屋行から号室×月の状態を出す | プログラム | scripts/jarvis_property_occupancy_monthly.py | 実装済 |
| 6 | やり取りから予兆を拾う | プログラム | scripts/jarvis_property_occupancy_from_mail.py --push（dashboard-push 内） | 実装済 |
| 7 | 明細の確定・予兆・今の記録を照合 | プログラム | jarvis_property_occupancy_monthly.decide_unit | 実装済 |
| 8 | 食い違いを確認ボタンで決める | 人 | 松野さん（Jarvis /properties の確認ボタン） | 実装済 |
| 9 | 号室の記録を保存 | プログラム | jarvis_property_occupancy_monthly.apply_plan（Supabase） | 実装済 |
| 10 | 画面の反映を確かめる | プログラム | jarvis_property_occupancy_monthly（status=occupied を読み直す） | 実装済 |
| 11 | 変化があった時だけ報告 | プログラム | scripts/jarvis_slack_webhook_post.py --agent 118 | 実装済 |
