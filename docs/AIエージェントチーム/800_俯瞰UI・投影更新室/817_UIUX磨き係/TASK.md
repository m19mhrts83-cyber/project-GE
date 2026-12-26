# TASK — 817 UIUX磨き係

| 項目 | 値 |
|---|---|
| task_id | uiux-weekly-setup-20261206 |
| agent_id | 817 |
| executor | claude（800俯瞰UI_ポン隊長） |
| status | done（2026-12-25 運用へ） |
| started_at | |
| finished_at | |

## 依頼

週替わりの UI/UX 磨きを回す土台。設計の正は大佐の設計案（2026-12-06）。採点表に改善ポイントの済み印（status・done_on・pr）、CLI `scripts/jarvis_uiux_week.py`、flow.json を用意した。隊長ボットと月9:00の定時は未作成（松野さんの了承後）。

## 完了条件

- [ ] 期待する成果物が `output/`（または記した外部パス）にある
- [ ] `tests/` のチェックを通す
- [ ] 報告先（`#report`／`#consult`／`#ops`）に1行出る

## 引き継ぎ

- 最終更新: 2026-12-08（毎日1テーマ版に変更。CLI に today／score／trend。定時は毎朝9:00・金12:00に隊長が変更済み）
- 完了したこと: 係の一式・flow.json・採点表の済み印・CLI を作成（2026-12-06）
- 残作業: 隊長の名前・初回12/7ダッシュボード・報告先 #report の確認（松野さん）／隊長ボットと定時の作成／flow.json の未確認を実物で埋める／社員ページの言い換え（flow.json の plain・plain_title）を書く

## 2026-12-23 社員の具体化（アイテム520・余り枠③）

- task_id: task_9f6c596cde3a / executor: claude_code（Orca worker） / status: done（PR のチェック待ち）
- 依頼: 型（319・113・317）に合わせて流れ図を埋め、試運転（dry-run・送信なし・削除なし・お金なし・本番の表なし・ログインなし）で動く実装とテストを作る。既に動いている所は作り直さない。
- やったこと: `scripts/jarvis_uiux_817.py`（dry-run だけ）・`scripts/tests/test_uiux_817.py`・flow.json の各工程の印と根拠・工程14の追加・未決 U6〜U9。
- 試運転の結果: 2026-12-23（水）loopware・テーマ候補18件。result=partial（n03 の線引き未決のため）・writes 0・失敗0。記録は `~/git-repos/.jarvis_state/817/`。
- 完了条件: [x] flow.json の未記入なし [x] テストが通る [x] 試運転1回（記録はリポの外） [ ] 未決 U6〜U9 の本人判断


## 2026-12-25 運用へ（アイテム520）

- 依頼: 松野さんの決定（大佐のおすすめどおり全部で本番へ）を反映。
- やったこと: `morning`・`size`・`sunday-report` を追加、flow.json・文書・登録簿を運用に。隊長の手順（ホームの skills/uiux-polish）と金曜の定時の指示を直した。
- 残り: [ ] 12/26 9:00 の実行記録を確かめる [ ] 1/1 12:00 の #report の日曜分を確かめる
