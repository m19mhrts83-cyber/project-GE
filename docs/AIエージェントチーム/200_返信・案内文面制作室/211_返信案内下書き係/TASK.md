# TASK — 211 返信案内下書き係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | （Todoist id または run_id） |
| agent_id | 211 |
| executor | cursor / claude_code / gencode / launchd / gha / … |
| status | queued |
| started_at | |
| finished_at | |

## 依頼

（何をするか。入力は `input/` または外部パス）

## 完了条件

- [ ] 期待する成果物が `output/`（または記した外部パス）にある
- [ ] `tests/` のチェックを通す
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告

## 成果物

- 

## メモ・障害

- 

## task_a7fa8ff05ae6
- status: done
- executor: codex
- 依頼: 対象3スクリプトの個人値を既存の設定読取へ移す。
- 完了条件: 文書・設定見本を更新、構文・既存テスト・PR CIを確認。送信・マージなし。
- 検証: 対象3ファイルの構文チェック・関連34テスト成功。既存の個人設定と旧定数の一致を値非表示で確認。実送信・マージなし。PRのCIは作成後に確認する。
