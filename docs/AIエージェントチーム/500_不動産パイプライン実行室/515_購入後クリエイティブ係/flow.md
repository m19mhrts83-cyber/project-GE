# 515 の作業フロー（募集素材の点検）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/515](https://jarvis-dashboard-amber.vercel.app/agent-team/515)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_d4e_RNt_JmLxU7eqAEB2laAX](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_d4e_RNt_JmLxU7eqAEB2laAX)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

Q1〜Q7 は確定（2026-12-26 松野さん）。空室→募集図面の流れは別の工程番号（[`空室募集図面_フロー_20261219.md`](./空室募集図面_フロー_20261219.md)）。

```
n01 手で呼ぶ[人] → n02 facts を読む[プログラム] → n03 過不足を点検[プログラム] → n04 記録[プログラム]
n04 ─直しがある→ n05 人が見る[人] ─文を直す→ n06 直し案[AI・頼んだ時だけ] ─採った→ n08 facts の新しい版[プログラム・--apply]
                               └─写真を撮る→ n07 撮影の指示[プログラム]
n04 ─ --apply → n08
n07・n08 ─ --post → n09 Slack[プログラム]（直しあり #report／読めない・書けない #ops）
n02 ─読めない・0件→ n09（#ops）
戻り: n05 → n03（今回の取り直し・1回まで）／次回の基準は本人が採用した物だけ n03 へ
```
