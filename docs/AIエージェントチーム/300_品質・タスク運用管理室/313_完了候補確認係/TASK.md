# TASK — 313 タスク処置係

> 2026-12-05 318へ統合: 313 の定時2本は止め、318 の毎朝10:30 の runner が回す（週の整理＝金曜の朝・閉じ漏れ＝毎朝）。フォルダとコードは残す。

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | （Todoist id または run_id） |
| agent_id | 313 |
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

- 2026-11-24 週の整理に一本化（金曜 20:00・A 済みました／B やめる提案）。初回本番は 2026-11-27（金）20:00。launchd 入れ替えは Mac main 追従後にラス隊長（手順は PROGRESS.md）。詳細は CLAUDE.md §0

- 2026-11-22 状態時刻ずれ（旧 digest.json が 11/07 止まり）と同じ候補の繰り返しを修正。「残す」は `cleanup.py --keep N`。詳細は CLAUDE.md 改善ログ

## 2026-12-21 人に渡せる作り（D）

- task_id: task_fe23a36bc319 / executor: codex / status: done（資料更新・ローカル検証完了。PRチェックは担当者が継続確認）
- 依頼: CLAUDE.md に指定の2節を追加し、手書き部分の個人設定を config/personal.example.env の変数名で案内する。
- 完了条件: 313・314・318 を1本のPRにまとめ、公開ガードとPRチェックを確認。マージ・定時変更・本番操作はしない。
- 検証: 3本の指定見出し・変数登録・見本へのリンク・シェル構文・自動生成ブロック保持、diff check、公開ガードが成功。実行コード・本番設定は変更していない。
