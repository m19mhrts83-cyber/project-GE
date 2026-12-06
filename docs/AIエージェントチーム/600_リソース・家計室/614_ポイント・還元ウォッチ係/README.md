# 【製作中】614 ポイント・還元ウォッチ係

**得る側**（テイチャン／Vポイント／ETC還元）の定例結果を、ダッシュボードに加え **Slack `#report`** へ短報する係。  
払う側の年会費ガードは **612**。

| 項目 | 内容 |
|---|---|
| テイチャン | 月・木 10:15 → `/vpoint` ＋ Slack |
| ETC還元 | 毎月20〜26日 → `/etc` ＋ Slack |
| Vポイント | 窓C定例 → `/vpoint` ＋ Slack |
| Slack見出し | `【614 ポイント還元｜…】`（番号＋短い役割語。「係」不要） |
| 組織図 | [ビルダー共有](https://agent-team-builder-teal.vercel.app/s/uksxiDIzE1AEckKH)（不動産・家計室） |
| 作業フロー素案 | [`flow.md`](./flow.md)（FlowForgeノードは未作成） |
| 指示書 | [`CLAUDE.md`](./CLAUDE.md) |

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/614](https://jarvis-dashboard-amber.vercel.app/agent-team/614)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

