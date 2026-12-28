# データアナリスト

> **【凍結・600室へ移管】2026-11-28 松野さん決定。** 構想（Zaim財務夜間分析・FlowForge `flow_TA9fHAyKHFlfTFb8fvpDG6Nh`）は **600室（ラコ隊長）へ移管**。300室では凍結（フォルダは残す）。理由: 中身が家計・財務で600室の担当であり、613 Zaim鮮度係・618 財務DBと重なるため。再開・実装は600室側で判断する。

ビルダー「物件と連絡の見守り隊」由来の**候補**。手順・権限・報告を埋めてから Flowforge／運用に進む。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/316](https://jarvis-dashboard-amber.vercel.app/agent-team/316)。flow.json はまだ（[`flow.md`](./flow.md) の図が今の正）
- FlowForge は移行期間の参考・読むだけ: [flow_TA9fHAyKHFlfTFb8fvpDG6Nh](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_TA9fHAyKHFlfTFb8fvpDG6Nh)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_TA9fHAyKHFlfTFb8fvpDG6Nh](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_TA9fHAyKHFlfTFb8fvpDG6Nh)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: （ビルダー上の担当をここに具体化）
- やらないこと: 了承なしの対外送信・秘密の再掲・勝手な完了 close

## 2. 動き出す合図

- 目安: 日次／夜間
- [ ] 人が頼む
- [ ] 時間
- [ ] 何かが届いたら
- [ ] 変化・失敗を見回ったら

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | △ | |
| CLI | △ | |
| ブラウザ | △ | |
| 画面操作 | × | 送信・課金は人 |

**人が確かめる**: 外に出す・金・削除。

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

受け渡しの正本は [`78_受け渡し体制`](../../78_受け渡し体制_20261222.md)（2026-12-22）。窓口は大佐（不在時は番頭さん）。依頼・進捗は #ai-hub の同じ案件スレッドで案件ID・担当・次の手をそろえる。状態は既存Supabase表、添付・長文はDrive。上の「Jarvisに依頼」は「大佐（不在時は番頭さん）へ」と読む（形式自体は変えない）。

## 5. 成果物の置き場

- このフォルダ: `logs/`
- 外部正本: （OneDrive / git-repos — 実装時に記入）

## 6. 作業手順（チェックリスト）

1. 対象データを読む
2. 手順どおり処理（未定義なら止めて `#consult`）
3. Slack に報告

## 人に渡す時に変える所

- 現在は凍結中で、財務夜間分析の構想は 600 室へ移管済み。316 のこのフォルダに実行コードや個人の設定値はありません。
- 600 室側で再開・実装する場合は、採用するデータ元・認証・保存先・通知先をその担当の実装と設定に合わせて決めます。このフォルダからは未確認です。

## 入れる物の一覧

- 316 のフォルダにあるのは役割・運用資料（`CLAUDE.md`、`flow.md`、`TASK.md`、`README.md` と `input/`・`output/`・`config/`・`scripts/`・`tests/` の案内）です。実行可能な Python、requirements、GHA workflow、launchd plist はありません。
- FlowForge の記録は移行期間の参照用です。600 室で別途作成した実行物・依存関係・認証方法があるかは、このフォルダでは未確認です。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成（ID 316） |
