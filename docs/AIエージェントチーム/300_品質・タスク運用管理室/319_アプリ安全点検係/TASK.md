# TASK — 319 アプリ安全点検係

## 2026-12-22 運用へ（アイテム520）

- executor: claude_code（Orca worker） / status: done（PR のチェック待ち。`employee_buildout.py mark --id 319 --stage operational` は大佐がマージ後）
- 答え: 「上げる」（頼まれた時に動く係。新しい定時は作らない。Vercel・Supabase を読むだけの入口が無い所は「未確認」と出す今の設計のまま）。
- 反映: registry status を運用へ・状態マーカー `00_🟢運用.md`・状態ボード・索引・ダッシュボード投影・CLAUDE.md の状態と改善ログ・flow.json（D11・review_log）。
- 要る登録: なし（定時・launchd・GHA は作らない）。読むだけの入口（U8）と表の適用（U9）は従来どおり大佐。


## 2026-12-21 6問の答えの反映（アイテム520）

- task_id: task_8d97e6ff8e80 / executor: claude_code（Orca worker） / status: done（PR のチェック待ち・マイグレーションは大佐の点検待ち）
- 依頼: U1=A・U2=B・U3=B・U4=A・U5=A・U6=A を反映。Supabase の表と Jarvis ダッシュボードの画面まで。答えを owner_decisions に残す。
- やったこと: 表 `app_security_319_runs`（マイグレーション・未適用）、画面 `/app-security-319`、スクリプトの記録・結果ファイルの受け取り・入口の有無、テスト、flow.json、owner_decisions 6件（surface=slack・employee=319・理由は空欄）。
- 止めている事: マイグレーションの適用（大佐の点検後・U9）、読み取り専用の入口の鍵（新しく要る・U8）。
- 完了条件: [x] テストが通る [x] 試運転 dry-run（書き込み0） [x] 答え6件を記録 [ ] 表の適用 [ ] 入口の鍵


## 2026-12-21 社員の具体化（アイテム520）

- task_id: task_af2de0d5c577 / executor: claude_code（Orca worker） / status: done（PR のチェック待ち）
- 依頼: 型（514・613・113）に合わせて流れ図を埋め、試運転（dry-run・送信なし・削除なし・お金なし）で動く実装とテストを作る。既に動いている所は作り直さない。
- やったこと: `scripts/jarvis_app_security_319.py`（dry-run だけ）とテスト `scripts/tests/test_app_security_319.py`。軽い点検は非公開リポの既存 GHA security-weekly の結果を読むだけ。flow.json の15工程を埋めた。
- 試運転の結果（件数だけ）: run_id 20261221T190103_ce7fe309・result=partial・writes 0/0/0/0。KURASHIFT のコード302・API40・画面36。週次（12/21）全体 要対応0・注意5・未実施0／KURASHIFT 分 注意2。急ぎの候補0。置き場未決で保存は保留。採用済み基準0件。
- 完了条件: [x] flow.json の未記入なし [x] テストが通る [x] 試運転1回（記録はリポの外） [ ] 未決 U1〜U7 の本人判断


規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | orca task_a479c0749c31（新設・下書き） |
| agent_id | 319 |
| executor | claude_code（Miss Lemon・Orca worker） |
| status | done（PR レビュー待ち。マージは松野さんの判断） |
| started_at | 2026-11-28 |
| finished_at | 2026-11-28 |

## 依頼（アイテム150）

300 室に 319 を**設計中**で新設する。今回は CLAUDE.md 下書き・流れ図・registry／部門・状態ボードまで。

## 完了条件

- [x] 社員フォルダ（CLAUDE.md・AGENTS.md・TASK.md・PROGRESS.md・flow.md・設計中マーカー）
- [x] 流れ図（番号・主体・実行者・作業・保存・報告・成功／部分成功／失敗・判断点・戻り矢印）
- [x] registry に 319（status 設計中・`flow_confirmed_at` なし）、01_部門.md・00_状態ボード.md・00_チーム索引.md に1行
- [x] 確定／案／未確認を分けて記載
- [x] 実点検・定時実行・権限の発行・KURASHIFT のコード読みはしていない

## 次の実装（松野さんが流れ図を見て了承した後）

1. 頻度・結果の置き場・報告先を決める（PROGRESS.md の表）
2. 置き場が決まったら、1本目（KURASHIFT 内部・軽い点検）を手動で実行
3. 結果を見て、定時化（GHA／launchd）と深い点検の頻度を決める
