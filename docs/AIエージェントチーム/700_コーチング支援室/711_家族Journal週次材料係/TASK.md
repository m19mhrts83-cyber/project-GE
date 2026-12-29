# TASK — 711 家族Journal週次材料係

| 項目 | 値 |
|---|---|
| task_id | task_101032d19628 / item 520 |
| agent_id | 711 |
| executor | codex（Orca worker） |
| status | done（試運転実装。PRチェック結果は引き渡し報告に記載） |
| started_at | 2026-12-30 |

## 依頼・範囲

715（同じ室・週次起動・報告）と516（開始時確認・dry-run・結果別報告）を型に、既存11工程を維持して試運転する。registry は候補のまま。既存の投影スクリプト・定時は置き換えない。

## 完了条件

- [x] flow.json / CLAUDE.md に既存・未実装・未確認と工程別の権限を記載
- [x] 架空データの正常・欠日・0件・取得失敗・排他・原本不変・外部操作禁止をテスト
- [x] run_id・結果・出力先を記録（本文はリポ外）
- [x] PR を作成（#1618）。CIの最終結果を引き渡し報告に記載し、マージしない

## 成果物

- scripts/jarvis_family_journal_trial_711.py（dry-run専用）
- scripts/jarvis_family_journal_weekly.py（既存パックへの入力ルート指定だけ追加）
- scripts/tests/test_family_journal_trial_711.py
- 実行記録と材料: ~/.jarvis_state/711/<run_id>/

## 未決・未確認

CLAUDE.md の Q1〜Q3。実Journal・Drive・定時・Notionの現在の実行ログは未検証。DB・外部送信・削除・お金・他ボットのホーム・定時を変更しない。

## 試運転結果（架空データ）

- run_id: `20261230T012609-2e865848f177`
- 結果: 成功（7/7日・本人確認未了、実データと外部接続は未検証）
- 出力: `~/.jarvis_state/711/20261230T012609-2e865848f177/`
- 専用テスト6件成功。未決Q1〜Q3はCLAUDE.md参照。

- PR: https://github.com/m19mhrts83-cyber/project-GE/pull/1618
