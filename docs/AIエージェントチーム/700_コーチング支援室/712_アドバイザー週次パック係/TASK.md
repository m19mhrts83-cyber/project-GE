# TASK — 712 アドバイザー週次パック係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | task_8ad7bf3116fd / item 520 |
| agent_id | 712 |
| executor | claude_code（Orca worker） |
| status | PR レビュー待ち |
| started_at | 2026-12-31 |

## 依頼

715・516 を型に、712 を試運転（dry-run）で動く状態にする。送信・削除・お金の操作・定時・DB の変更はしない。

## 完了条件

- [x] flow.json / CLAUDE.md に既存・未実装・未決・仮置きを記載
- [x] 架空データのテスト（成功・部分・失敗・除外・排他・入力不変・投稿や書き込みの口なし）
- [x] 1回試運転して出力とログを確認
- [x] PR（https://github.com/m19mhrts83-cyber/project-GE/pull/1660・マージはしない）

## 成果物

- `scripts/jarvis_advisor_pack_trial_712.py`・`scripts/tests/test_advisor_pack_trial_712.py`
- 実行ごとの出力とログ: `output/<run_id>/`（`draft.md`・`consult.txt`・`report.txt`・`run.log`・`run.json`。git に入れない）

## 試運転の結果（架空データ・2026-12-31）

- run_id `20261231T112441-a1f1638782c9`／対象 2026-12-19〜12-25／成功（数字3・進捗3・論点候補4・除外0）
- 実データ・外部接続は未検証

## 定時の案（有効にしていない）

未決 Q4 の後。案: 材料パックの後の時刻に dry-run を呼ぶ。今は launchd・GHA・Orca の定時を作らない。
