# フロー（AIオートメーション／Flowforge 写し）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/713](https://jarvis-dashboard-amber.vercel.app/agent-team/713)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_kQekwhhUuGTiEJJGOFu-b2zK](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_kQekwhhUuGTiEJJGOFu-b2zK)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

正本は [flow.json](flow.json)。候補のまま。送信・削除・お金の操作・外部への書き込みなし。

```mermaid
flowchart TD
 n01[1 人: 手動で起動] --> n02[2 プログラム: 指示文を読む]
 n02 --> n03[3 プログラム: 道具の記録を読む]
 n03 --> n04[4 プログラム: 整理・秘密を外す]
 n04 --> n05[5 プログラム: 下書き]
 n05 --> n06[6 プログラム: ローカルに保存]
 n06 -.未接続.-> n07{7 人: 承認するか}
 n07 -.未実装.-> n08[8 外部: 確定にする]
 n08 -.未実装.-> n09[9 外部: 予定に紐付け]
 n09 -.未接続.-> n10[10 プログラム: 記録と報告の文面案]
 n06 --> n10
 n02 -->|材料が両方無い: 直して新run| n02
 n03 -->|道具の異常: 下書きを保留（仮置き）| n10
 n07 -.直し.-> n05
```

試運転は n01〜n06・n10（すべてローカル）。n07〜n09 は自動で通らない。
詳しくは [CLAUDE.md](CLAUDE.md)、結果は [TASK.md](TASK.md)。
