# 代行指揮枠切替係

ID: **813**（2026-11-05 に611へ統合・廃止。以後は`600_…/611_…/flow.md`を参照）。報告先: Slack `#ops`（切替承認は `#consult`）。Jarvis は候補外で俯瞰。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/813](https://jarvis-dashboard-amber.vercel.app/agent-team/813)。flow.json はまだ（[`flow.md`](./flow.md) の図が今の正）
- FlowForge は移行期間の参考・読むだけ: [flow_whqVaN6KcGoUZnFpJKJjL7jN](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_whqVaN6KcGoUZnFpJKJjL7jN)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_whqVaN6KcGoUZnFpJKJjL7jN](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_whqVaN6KcGoUZnFpJKJjL7jN)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること:
  - 実行ツール（Claude Code／Codex／GenCode 等）の **枠切れ・制限**を検知し、代行チェーン切替を提案する
  - **611 リソース制約要約係**の週次／臨時サマリーと連携し、枠だけでなく **社員の動く頻度**もコントロール対象にする
  - 切替・頻度変更は **提案書 → `#consult` 承認 → Jarvis 反映**（無断切替禁止）
- やらないこと:
  - Jarvis の俯瞰指揮を奪う／無言でツールを切り替える
  - kintone・Datadog 等、未採用監視を正にしない（正は既存ログ・GHA・利用枠画面・611サマリー）
  - 秘密キーのローテや課金変更の単独実行

## 2. 動き出す合図

- [x] 変化・失敗: 枠逼迫・429／利用上限・連続 Fail
- [x] イベント: 611 から「頻度・枠コントロール要」の申し送り
- [x] 人が頼む: 「代行に切り替えて」「枠がヤバい」
- [ ] 時間: 日次固定は必須にしない（既存見回りに相乗り可）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ✅ | 611サマリー・Failログ |
| CLI | ✅ | GHA／state 読取 |
| 外部連携 | △ | Slack `#ops`／`#consult` |
| ブラウザ | △ | 各ツールの利用枠確認（値はチャット禁止） |

**人が確かめる（必須）**: 代行チェーンの本番切替、有料枠の増減、複数社員の頻度一括変更。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 検知・切替結果 | Slack `#ops` |
| 切替／頻度の承認 | Slack `#consult` |
| Jarvis 実行依頼 | Todoist `要Jarvis連携`（了承後） |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

- 本フォルダ `logs/`
- 連携: `611_リソース制約要約係` の週次表
- 反映先候補: `agents_registry.yaml` note・launchd・FlowForge スケジュール（Jarvis）

## 6. 作業手順

1. 利用状況・枠・Fail を確認（611材料があれば先に読む）
2. **1枚手順** [`35_枠切れBCP_1枚_20261017.md`](../../35_枠切れBCP_1枚_20261017.md) に沿う（チェーン: GenCode → Claude Code → Codex）
3. 切替候補（ツールA→B）と、必要なら **頻度の減／増**をセットで書く
4. `#consult` で承認待ち（自動適用しない）
5. 承認後 Jarvis が反映 → `#ops` に完了1通

**注意**: 定例 GHA／launchd は枠切れでも止まらない。代行・対話だけ切替対象（[`34_`](../../34_定期実行とAI使用量_20261017.md)）。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | スタブ |
| 2026-10-10 | 611連携・頻度コントロールを役割に追加。未採用監視ツールを排除 |
| 2026-10-17 | 枠切れ1枚（35）へリンク。定期は枠非依存と明記 |
