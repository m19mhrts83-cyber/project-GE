# TASK — 812 残り棚棚卸し係（運用）

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・運用化） |
| agent_id | 812 |
| executor | Chappy（Codex） |
| status | done（実装・dry-run完了。PRチェック確認・マージは別） |
| started_at | 2026-12-29 |
| finished_at | 2026-12-29 |

## 依頼・確定事項

12/29 松野さんの「おすすめ（Q1〜Q5）全部で本番へ」を反映。
Q1=A 報告のみ（更新・closeは寿限無・318）、Q2=B 土曜朝、Q3=B 停滞30日／閉じ確認90日、Q4=B #opsに件数と題名最大10件を1通、Q5=A Todoist＋残り棚md。

## 完了条件

- [x] flow.json／flow.md／CLAUDE.md／README／登録簿を運用へ。Q1〜Q5回答とreview_logを記録
- [x] run実行口・環境ファイルの安全な読取・トークン不足時の停止を追加
- [x] 題名10件上限・送信なし・週の二重投稿防止・翌週同内容の投稿のテスト
- [x] テスト20件OK・実データdry-runがok（run 812-20261229T231748）
- [x] 定時案と実行コマンドをPRへ。定時登録はしない

## 検証・安全

実データdry-run: Todoist 11/11プロジェクト・未完了129件・残り棚md13件・閉じ確認2件。送信0・更新0。
題名入りの本文は `~/.jarvis_state/812/reports/812-20261229T231748.slack.txt`（非公開・権限600）。実題名は公開リポ・PRへ転記しない。
テストは架空の値のみ。本番Slack投稿・Todoist更新/close・削除・お金の操作なし。隊長のホーム・定時は触らない。

## 暫定・残作業

- 変化なしでも毎週1通を暫定採用（投稿省略の判断は今後）
- 時刻案: 毎週土曜09:00 JST。大佐がPRマージ後にOrca定時へ登録する
- 定時コマンド: `cd ~/git-repos && ~/selenium_env/venv/bin/python scripts/jarvis_shelf_inventory_812.py run`
- 本番投稿は未検証。マージ後の初回定時で確認する
- 候補マーカー・状態ボードは手で変更せず週次同期に任せる

## 成果物

`scripts/jarvis_shelf_inventory_812.py`、`scripts/tests/test_shelf_inventory_812.py`、`.github/workflows/shelf-trial-812-test.yml`、社員文書・registry・ダッシュボード投影。
