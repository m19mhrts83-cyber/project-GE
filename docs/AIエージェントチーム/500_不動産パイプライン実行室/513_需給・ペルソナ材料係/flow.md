# フロー（AIオートメーション／Flowforge 写し）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/513](https://jarvis-dashboard-amber.vercel.app/agent-team/513)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_dd86n-D2nu5pFF1iiQiqRcoc](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_dd86n-D2nu5pFF1iiQiqRcoc)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

状態: **運用**（2026-12-26 松野さん決定）。図の本人確認は後追い。工程の正本は [`flow.json`](./flow.json)。

```mermaid
flowchart TD
  n01["01 ⚙️ プログラム｜起動（平日8:30）"]
  n02["02 ⚙️ プログラム｜需給ノートと案件の台帳を読む"]
  n03["03 ⚙️ プログラム｜公開の需給調査が届いているか"]
  n04["04 ⚙️ プログラム｜需給の結論がそろっているか"]
  n05["05 ⚙️ プログラム｜ペルソナの行がそろっているか"]
  n06["06 👤 人｜人が欠けと中身を確かめる"]
  n07["07 ⚙️ プログラム｜検討の表へ反映されたかを確かめる"]
  n08["08 ⚙️ プログラム｜前の回と比べて、増えた時だけ報告"]
  n01 -->|"停止指定なし"| n02
  n02 -->|"ノートが読めた"| n03
  n03 --> n04
  n04 --> n05
  n05 -->|"欠けがある"| n06
  n05 -->|"欠けの有無にかかわらず点検する"| n07
  n06 -->|"確かめた後"| n07
  n07 --> n08
  n02 -->|"読めない・0件（失敗として報告）"| n08
  n06 -.->|"今回の取り直し: S3／S5 に出し直して届いた"| n03
  n06 -.->|"次回の基準: 本人が採用した見方を点検の項目に足す"| n04
```
