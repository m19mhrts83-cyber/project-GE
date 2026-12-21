# TASK — 511 問合せ催促の下書きと個別了承

- task_id: inquiry-reminder-draft-approval
- executor: codex
- status: done（実装・ローカル検証。未マージPRのCI・指摘は最終報告で確認）
- started_at: 2026-12-19

## 依頼・完了条件

返事待ち7日で同一スレッドに催促下書き。1物件1回、既存メール了承経路のみで送信。
催促後さらに7日なら見送り候補の報告だけ。113の内見催促は対象外。
モック検証・本番読取だけのdry-run・PRチェック確認まで。マージ・本番更新・定時登録なし。

## 成果物

手順・設定・復旧の説明は [inquiry_reminder.md](./inquiry_reminder.md)。

## 完了記録

- PR: https://github.com/m19mhrts83-cyber/project-GE/pull/1139
- Python対象15テスト、ダッシュボード対象7テスト、ダッシュ全470テスト、通常ビルド通過。
- Python全体3,744テスト（7 skip）通過後、報告抑制の対象テストを追加検証。
- 2026-12-19追加：1日の下書き上限5（設定ファイル `dailyDraftLimit`）。新しい順に5件、残りは翌日以降。Python対象20テスト・Python全体3,752テスト（9 skip）通過。本番dry-run：候補57件→本日5件・翌日以降52件、日時不明2件は対象外。
- 本番は件数読取のみ。送信・下書き作成・DB更新・定時登録・マージなし。
- 2026-12-19 定時登録（アイテム505・松野さん「登録する」）：GHA `inquiry-reminder-daily.yml` 毎朝 08:10 JST `--apply`（Mac 定刻キック対象）。登録前の本番 dry-run は件数のみ（候補57→本日5・翌日以降52・日時不明2）。migration 不要（列適用済み）。
