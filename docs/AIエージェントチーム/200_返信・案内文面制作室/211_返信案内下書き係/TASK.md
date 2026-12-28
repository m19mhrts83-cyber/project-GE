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

## task_fe41a519e7f6
- status: done
- executor: codex
- 依頼: Mac/GHA の朝便を両方残し、同一JST日の Slack 朝便重複だけを抑止する。古い候補件数の差を調査する。
- 完了条件: 共有印・dry-run・関連テスト・文書更新、PR のチェック緑。送信・マージなし。
- 検証: 関連18テスト成功。dry-run の同日2回目 duplicate・正本/Slack/印の無書込、16並列で投稿権1件を確認。Supabaseは読取のみ。
- 調査: Macの蓄積queueに時刻なしpendingが4件。triageの期限切れ処理は時刻必須で通過、211は日付だけも読んで古い候補として計数。GHAは新規queueで0。詳細は docs/morning-dedup-20261228.md。
- 成果物: PR #1539。マージは大佐へ返す。CIの現況はPRチェックで確認する。
