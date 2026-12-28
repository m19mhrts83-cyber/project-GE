# データアナリスト

> **【凍結・600室へ移管】2026-11-28 松野さん決定。** 構想（Zaim財務夜間分析・FlowForge `flow_TA9fHAyKHFlfTFb8fvpDG6Nh`）は **600室（ラコ隊長）へ移管**。300室では凍結（フォルダは残す）。理由: 中身が家計・財務で600室の担当であり、613 Zaim鮮度係・618 財務DBと重なるため。再開・実装は600室側で判断する。

ビルダー「物件と連絡の見守り隊」由来の**候補**。手順・権限・報告を埋めてから Flowforge／運用に進む。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/316](https://jarvis-dashboard-amber.vercel.app/agent-team/316)。flow.json はまだ（[`flow.md`](./flow.md) の図が今の正）
- FlowForge は移行期間の参考・読むだけ: [flow_TA9fHAyKHFlfTFb8fvpDG6Nh](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_TA9fHAyKHFlfTFb8fvpDG6Nh)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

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
