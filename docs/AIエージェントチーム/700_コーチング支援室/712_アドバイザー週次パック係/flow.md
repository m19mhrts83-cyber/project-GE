# フロー（AIオートメーション／Flowforge 写し）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/712](https://jarvis-dashboard-amber.vercel.app/agent-team/712)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_IiBZKm1hgAZJ5AH7Vv6p9ZLl](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_IiBZKm1hgAZJ5AH7Vv6p9ZLl)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

正本は [flow.json](flow.json)。候補のまま。送信・削除・お金の操作なし。

```mermaid
flowchart TD
 n01[1 人: 手動で起動] --> n02[2 プログラム: 材料を読む]
 n02 --> n03[3 プログラム: 論点の候補]
 n03 --> n04[4 プログラム: 下書き]
 n04 --> n05[5 プログラム: 相談の文面案]
 n05 -.未接続.-> n06{6 人: 論点を確認}
 n06 -.未実装.-> n07[7 未決: 整形]
 n07 -.未実装.-> n08[8 外部: Drive保存]
 n08 -.未接続.-> n09{9 人: 送るか判断}
 n09 -.-> n10[10 プログラム: 異常の文面案]
 n10 --> n11[11 プログラム: 記録と報告案]
 n02 -->|両方読めない: 直して新run| n02
 n02 -->|読取失敗・欠け| n10
 n06 -.論点の直し.-> n04
 n09 -.下書きの直し.-> n07
```

試運転は n01〜n05・n10・n11（すべてローカル）。n06〜n09 は自動で通らない。
詳しくは [CLAUDE.md](CLAUDE.md)、結果は [TASK.md](TASK.md)。
