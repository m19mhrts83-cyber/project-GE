# 購入後クリエイティブ係

ID: **515**。部門: 不動産パイプライン実行室（500）。  
Grok S系の **Mac側検収・適用・停滞見回り**（調査本文の再発明はしない）。候補スタブ。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/515](https://jarvis-dashboard-amber.vercel.app/agent-team/515)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_d4e_RNt_JmLxU7eqAEB2laAX](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_d4e_RNt_JmLxU7eqAEB2laAX)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_d4e_RNt_JmLxU7eqAEB2laAX](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_d4e_RNt_JmLxU7eqAEB2laAX)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: S10–S13（MAP/マイソク等）のDrive・Prompt同期点検
- やること（2026-12-19〜・試作）: 空室が出たら、物件の事実1枚（facts.json）から募集図面 pptx と周辺MAP（OSM 白地図）の下書きを作る。フローと道具は [`空室募集図面_フロー_20261219.md`](./空室募集図面_フロー_20261219.md)（`scripts/vacancy_flyer.py`・`scripts/vacancy_notice_detect.py`）
- やらないこと: 対外送信の無断実行／Grok調査の丸写し再実装／秘密の再掲

## 2. 動き出す合図

- [ ] 人が頼む
- [ ] 時間
- [ ] 何かが届いたら（案: 管理会社の解約通知メール＝`vacancy_notice_detect.py --precheck`。launchd は未登録・了承待ち）
- [ ] 変化・失敗を見回ったら:

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| CLI | ○ | KURASHIFT／yoritoori 系（ゲート遵守） |
| ブラウザ | △ | |
| 画面操作 | × | 送信は人 |

**人が確かめる**: 対外送信・金・削除。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告 | Slack `#ops` |
| 要判断 | Slack `#consult` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5–6. 成果物・手順

（設計時に埋める。対応Grok: プラン Phase C 表）

- 空室 → 募集図面・周辺MAP: [`空室募集図面_フロー_20261219.md`](./空室募集図面_フロー_20261219.md)。物件のデータ（facts・型の設定・見張りの設定）は OneDrive の物件フォルダ／`_道具_空室から募集図面_20261219/`。リポに物件名・金額を書かない

## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-10-09 | Phase C スタブ作成（ID 515） |
| 2026-12-19 | 空室→募集図面・周辺MAP の道具とフロー（1物件専用の作りを物件に依らない形へ）。きっかけ＝解約通知メール（松野さん決定）。自動実行は未登録 |
