# 【設計中】615 円動向報告係

USD/JPY の推移をグラフ付きで報告する係。**売買推奨・ポジション指図はしない**（報告＋見立てのみ）。

| 項目 | 内容 |
|---|---|
| 本線 | `scripts/jarvis_yen_rate_watch.py`（Yahoo USDJPY=X → Frankfurter フォールバック） |
| グラフ | 直近31日＝日足／それ以前〜24ヶ月＝月次。高安・終値・前日比／1ヶ月／1年 |
| Slack | `#report` `【615 円動向報告｜USDJPY】`（番号＋短い役割語。「係」不要） |
| ダッシュ | `/yen`（Supabase `yen_rate_daily`＋`watch_status.yen_rate`。`--apply` で投影） |
| 見立て | 確率表現の円換算感度コメントのみ（あかつき／Bloomo 文脈。売買指図なし） |
| 定期 | GHA 月・木 08:00 JST（`yen-rate-watch.yml`）。稼働の見方は [`CLAUDE.md`](./CLAUDE.md) §8（リポの reports/ は GHA ではコミットされない） |
| 組織図 | [ビルダー共有](https://agent-team-builder-teal.vercel.app/s/uksxiDIzE1AEckKH) |
| 作業フロー素案 | [`flow.md`](./flow.md)（FlowForge 未作成） |
| 指示書 | [`CLAUDE.md`](./CLAUDE.md) |
| 停止 | `JARVIS_YEN_RATE_WATCH_DISABLE=1` または state `disabled` |

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/615](https://jarvis-dashboard-amber.vercel.app/agent-team/615)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

